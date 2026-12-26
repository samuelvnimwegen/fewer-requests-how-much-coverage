"""Pick the tests of a smaller suite from a recording of any framework."""

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lesstests.select.selection import Budget, CoverageMatrix, CoverageSelector, CoverBudget, SmallestCover
from lesstests.suite.items import ItemSet, TrafficItems
from lesstests.suite.layout import SuiteRecording


@dataclass(frozen=True, slots=True)
class Pick:
    """The tests one budget keeps, in run order, with what they still reach."""

    budget: str
    tests: list[str]
    requests: int
    items: Counter[str]

    def to_dict(self) -> dict[str, Any]:
        """Turn the pick into JSON friendly counts.

        Returns:
            The number of tests and requests, and the kept items per family.
        """
        return {"tests": len(self.tests), "requests": self.requests, "items": dict(sorted(self.items.items()))}


class SuitePicker:
    """Picks from the pool of a recording with the selectors of the Select step.

    The pool holds the tests that passed and own at least one request. A test with no request has no items, so
    no pick could ever want it.
    """

    def __init__(self, recording: SuiteRecording) -> None:
        """Read the items and build the pool."""
        self.recording = recording
        self.traffic = TrafficItems(recording)
        counts = recording.requests
        self.tests = sorted(test for test in recording.tests if counts[test] > 0 and recording.passed(test))
        self.no_requests = [test for test in recording.tests if not counts[test] and recording.passed(test)]
        self.per_test = {test: self.traffic.per_test[test] for test in self.tests}
        self.requests = {test: counts[test] for test in self.tests}

    @property
    def no_request_notice(self) -> str:
        """Explain why some passing tests are outside the pool and the pick."""
        count = len(self.no_requests)
        subject = "test" if count == 1 else "tests"
        return (
            f"{count} passing {subject} with no recorded request stayed out of the pool and pick. "
            "Check the address if you expected API calls."
        )

    @property
    def target(self) -> ItemSet:
        """Every item a test of the pool reaches."""
        return self.traffic.of(self.tests)

    def pick(self, budget: Budget | CoverBudget) -> Pick:
        """Pick the smallest cover, or the share of the pool with the most items.

        Returns:
            The pick. Both selectors break a tie by the fewest requests.
        """
        if isinstance(budget, CoverBudget):
            chosen = SmallestCover().select(self.per_test, self.requests, self.target)
        else:
            matrix = CoverageMatrix(self, self.requests, self.tests)
            chosen = CoverageSelector().select(matrix, budget.size(len(self.tests)))
        kept = set(chosen)
        in_order = [test for test in self.recording.tests if test in kept]
        return Pick(budget.label, in_order, sum(self.requests[test] for test in chosen), self.families(chosen))

    def families(self, tests: list[str]) -> Counter[str]:
        """Count the items some tests reach, per family.

        Returns:
            The count per family name.
        """
        return Counter(item[0] for item in self.traffic.of(tests).items)

    @staticmethod
    def retire(out: Path, current: set[str]) -> None:
        """Remove obsolete picks and the old report. With no replacement, remove the order and summary too.

        Raises:
            ValueError: If the previous summary cannot be read.
        """
        summary = out / "reduction.json"
        if not summary.is_file() or summary.is_symlink():
            return
        try:
            previous = json.loads(summary.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"Cannot read {summary} of an earlier run. Remove it or use another folder") from error
        if not isinstance(previous, dict) or not isinstance(previous.get("picks"), dict):
            return
        for label in previous["picks"].keys() - current:
            # A saved label is data. Only a budget can name an output file.
            if re.fullmatch(r"cover|[0-9]+(?:\.[0-9]+)?(?:e[+-][0-9]+)?%", label):
                (out / f"{label.removesuffix('%')}.txt").unlink(missing_ok=True)
        markdown = out / "report.md"
        if markdown.is_file() and not markdown.is_symlink():
            with markdown.open("rb") as stream:
                if stream.readline(64).strip() == b"# REST API test reduction":
                    for name in ("report.md", "report.html", "limits.json"):
                        (out / name).unlink(missing_ok=True)
        if not current:
            (out / "order.txt").unlink(missing_ok=True)
            summary.unlink()

    def reduce(self, budgets: list[Budget | CoverBudget], out: Path, *, report: bool = False) -> dict[str, Any]:
        """Pick at every budget and write one list per budget, the run order and `reduction.json`.

        Returns:
            The summary that was written.
        """
        out.mkdir(parents=True, exist_ok=True)
        picks = [self.pick(budget) for budget in budgets]
        self.retire(out, {pick.budget for pick in picks})
        for pick in picks:
            (out / f"{pick.budget.rstrip('%')}.txt").write_text("".join(f"{test}\n" for test in pick.tests), "utf-8")
        recorded = self.recording.tests
        (out / "order.txt").write_text("".join(f"{test}\n" for test in recorded), "utf-8")
        summary = {
            "tests": len(recorded),
            "pool": len(self.tests),
            "no_requests": len(self.no_requests),
            "not_passed": sum(not self.recording.passed(test) for test in recorded),
            "requests": len(self.recording.calls),
            "pool_requests": sum(self.requests.values()),
            "unowned": self.recording.unowned,
            "items": dict(sorted(self.families(self.tests).items())),
            "picks": {pick.budget: pick.to_dict() for pick in picks},
        }
        (out / "reduction.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        if report:
            from lesstests.suite.report import PickReport

            PickReport(self, picks).write(out)
        return summary


class ReductionReport:
    """The summary of a reduction as a Markdown table."""

    def __init__(self, summary: dict[str, Any]) -> None:
        """Keep the summary written by `SuitePicker.reduce`."""
        self.summary = summary

    def markdown(self) -> str:
        """Write one row per pick, with the share of tests, requests and items it keeps.

        Returns:
            The report text.
        """
        pool, requests = self.summary["pool"], self.summary["pool_requests"]
        items = sum(self.summary["items"].values())
        lines = [
            f"{self.summary['tests']} recorded tests, {pool} in the pool with {requests} requests and {items} items.",
            "",
            "| Budget | Tests | Requests | Items |",
            "|---|---|---|---|",
        ]
        for budget, pick in self.summary["picks"].items():
            kept = sum(pick["items"].values())
            lines.append(
                f"| {budget} | {self._share(pick['tests'], pool)} | {self._share(pick['requests'], requests)} "
                f"| {self._share(kept, items)} |"
            )
        return "\n".join(lines) + "\n"

    @staticmethod
    def _share(part: int, whole: int) -> str:
        return f"{part} of {whole} ({part / whole:.1%})" if whole else "0 of 0"
