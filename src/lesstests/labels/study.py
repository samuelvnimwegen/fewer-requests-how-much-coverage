"""Scores the saved versions of a `select` run on hand labels: the distinct labelled faults each one keeps."""

import json
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from lesstests.bench.versions import VersionPlan
from lesstests.labels.labels import LabelFile
from lesstests.privacy import write_private
from lesstests.record.recording import Recording
from lesstests.select.selection import Budget
from lesstests.subject.java import Outcome


@dataclass(frozen=True, slots=True)
class SavedVersion:
    """One version a `select` run saved: its name, its budget, its draw and the tests it kept."""

    version: str
    budget: float | str
    draw: int
    tests: tuple[str, ...]


class SavedSelection:
    """The versions in a `selection.json`, from the budget study or from the minimum cover."""

    def __init__(self, versions: list[SavedVersion]) -> None:
        """Keep the versions in the order saved."""
        self.versions = versions

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read the file a `select` run wrote.

        Returns:
            The saved versions.
        """
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "versions" in raw:
            return cls([SavedVersion(v["version"], v["budget"], v["draw"], tuple(v["tests"])) for v in raw["versions"]])

        # The minimum cover saves named groups, and the group Original is the full suite.
        groups = {name: group for name, group in raw["groups"].items() if name != VersionPlan.ORIGINAL}
        return cls([SavedVersion(name, "cover", 0, tuple(group["tests"])) for name, group in groups.items()])

    def draws(self) -> list[list[SavedVersion]]:
        """Put the draws of one version at one budget together.

        Returns:
            One list per budget and version name, in the order saved.
        """
        found: dict[tuple[float | str, str], list[SavedVersion]] = {}
        for version in self.versions:
            found.setdefault((version.budget, version.version), []).append(version)
        return list(found.values())


class KnownBugsStudy:
    """Counts what the full suite and every saved version keep of the labels. It runs nothing.

    A version keeps a fault when it keeps at least one test that shows it. The outcome of that test in the recording
    does not count, since the label says what the test showed when a person read it.
    """

    def __init__(self, recording: Recording, labels: LabelFile, selection: SavedSelection) -> None:
        """Keep the three inputs."""
        self._recording = recording
        self._labels = labels
        self._selection = selection

    def run(self, out: Path) -> dict[str, Any]:
        """Score every version and write `known-bugs.json` and `report.md` to `out`.

        Returns:
            The result, as saved.

        Raises:
            ValueError: If a saved version keeps a test the recording does not hold.
        """
        outcomes = {record.test.id: record.outcome for record in self._recording.records()}
        self._labels.require(outcomes)
        strangers = sorted({test for version in self._selection.versions for test in version.tests} - set(outcomes))
        if strangers:
            raise ValueError(f"The saved versions keep tests the recording does not hold, such as {strangers[0]}")
        passed = {test for test, outcome in outcomes.items() if outcome is Outcome.PASSED}
        versions, summary = [], []
        for draws in self._selection.draws():
            name = {"version": draws[0].version, "budget": draws[0].budget}
            scores = [self._labels.score(version.tests).to_dict() for version in draws]
            versions += [{**name, "draw": version.draw, **score} for version, score in zip(draws, scores, strict=True)]
            summary.append({**name, "draws": len(draws), **self._spread(scores)})
        result = {
            "tests": len(outcomes),
            "labels_sha256": self._labels.digest,
            "fault_labels": list(self._labels.fault_labels),
            "groupings": list(self._labels.groupings),
            "full": self._labels.score(outcomes).to_dict(),
            "passed_with_fault_label": sorted(test for test in passed if self._labels.shows_fault(test)),
            "summary": summary,
            "versions": versions,
        }
        out.mkdir(parents=True, exist_ok=True)
        write_private(out / "known-bugs.json", json.dumps(result, indent=1))
        (out / "report.md").write_text(KnownBugsReport(result).markdown(), encoding="utf-8")
        return result

    @classmethod
    def _spread(cls, rows: list[Any]) -> Any:
        """Summarise each count over the draws, keeping the shape of one score.

        Returns:
            The mean, lowest and highest in place of every count.
        """
        if isinstance(rows[0], dict):
            return {key: cls._spread([row[key] for row in rows]) for key in rows[0]}
        return {"mean": float(statistics.mean(rows)), "lowest": min(rows), "highest": max(rows)}


class KnownBugsReport:
    """Turns `known-bugs.json` into one Markdown table of labelled faults and labelled tests kept."""

    def __init__(self, result: dict[str, Any]) -> None:
        """Keep the parsed results."""
        self._result = result

    def markdown(self) -> str:
        """Write the report.

        Returns:
            The report as Markdown.
        """
        full = self._result["full"]
        groupings, labels = self._result["groupings"], list(full["labelled"])
        passed = self._result["passed_with_fault_label"]
        columns = [f"Faults, {grouping}" for grouping in groupings] + labels + ["No label"]
        lines = [
            "# Labelled faults kept per budget",
            "",
            f"{self._result['tests']} tests, of which {sum(full['labelled'].values())} carry a hand label. "
            f"Labels that mark a real fault: {', '.join(self._result['fault_labels'])}. "
            "A fault column counts the distinct labelled faults a version keeps under that grouping. "
            "A version keeps a fault when it keeps at least one test that shows it, whatever the outcome of that test "
            "in the recording. Every other column counts kept tests with that label. "
            "A version with several draws shows the mean, with the lowest and highest draw.",
            "",
            f"Tests with a fault label that passed in the recording: {len(passed)}."
            + "".join(f"\n* `{test}`" for test in passed),
            "",
            "| Budget | Kept | Version | " + " | ".join(columns) + " |",
            "|---|---:|---|" + "---:|" * len(columns),
            f"| 100% | {full['kept']} | Full suite | " + " | ".join(map(str, self._counts(full))) + " |",
        ]
        for row in self._result["summary"]:
            budget = row["budget"] if isinstance(row["budget"], str) else Budget(row["budget"]).label
            kept = row["kept"]
            size = str(kept["lowest"]) if kept["lowest"] == kept["highest"] else self._cell(kept, row["draws"])
            cells = [self._cell(spread, row["draws"]) for spread in self._counts(row)]
            name = row["version"].replace("-", " ").capitalize()
            lines.append(f"| {budget} | {size} | {name} | " + " | ".join(cells) + " |")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _counts(score: dict[str, Any]) -> list[Any]:
        """Line up one score with the table columns.

        Returns:
            The faults per grouping, the tests per label and the tests without a label.
        """
        return [*score["faults"].values(), *score["labelled"].values(), score["unlabelled"]]

    @staticmethod
    def _cell(spread: dict[str, Any], draws: int) -> str:
        if draws == 1:
            return str(spread["lowest"])
        return f"{spread['mean']:.2f} ({spread['lowest']}, {spread['highest']})"
