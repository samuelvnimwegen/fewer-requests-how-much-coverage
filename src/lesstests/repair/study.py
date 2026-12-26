"""Run a picked list alone, repair its red tests and check the repaired list."""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from lesstests.previous import PreviousResults, exclusive_output
from lesstests.privacy import write_private
from lesstests.repair.loop import OutOfRuns, RepairLoop, Run
from lesstests.suite.display import Display


@dataclass(frozen=True, slots=True)
class Scope:
    """Which tests share one server. Without a pattern the whole suite is one scope."""

    pattern: re.Pattern[str] | None = None

    def of(self, test: str) -> str:
        """Name the scope of a test.

        Returns:
            The first group of the match, the whole match without a group, or the empty name without a match.
        """
        match = self.pattern.search(test) if self.pattern else None
        if match is None:
            return ""
        return match.group(1) if match.groups() else match.group(0)


class AloneStudy:
    """The Repair step on one picked list.

    A kept test counts as red when it is red in every run of the list alone. The pick came from tests that
    passed in the full suite, so such a test fails only because other tests are gone. A test that is red in
    some runs only is reported and left alone.
    """

    def __init__(self, order: list[str], kept: list[str], scope: Scope, run: Run, repeats: int = 2) -> None:
        """Keep the plan order, the picked list, the scope rule and the run function.

        Raises:
            ValueError: If a kept test is not in the order.
        """
        selected = set(kept)
        unknown = selected.difference(order)
        if unknown:
            raise ValueError(f"The order holds no test named {sorted(unknown)[0]}")
        self.order = order
        self.kept = [test for test in order if test in selected]
        self.scope = scope
        self.run = run
        self.repeats = repeats

    def _alone(self, tests: list[str]) -> list[set[str] | None]:
        """Run a list the set number of times.

        Returns:
            The red tests of each run. A run that could not start is left out.
        """
        results: list[set[str] | None] = []
        try:
            for _ in range(self.repeats):
                results.append(self.run(tests))
        except OutOfRuns:
            pass
        return results

    def repair(self, out: Path) -> dict[str, Any]:
        """Run the list alone, repair it and write `repaired.txt` and `repair.json`.

        Returns:
            The summary that was written.
        """
        with exclusive_output(out):
            return self._repair(out)

    def _repair(self, out: Path) -> dict[str, Any]:
        """Keep all runs and both result files under the same lock.

        Returns:
            The summary of the repair.

        Raises:
            RuntimeError: If a run of the picked list gave no usable report.
        """
        previous = PreviousResults(out)
        if (out / "repair.json").is_file():
            previous.keep(out / "repair.json")
            previous.keep(out / "repaired.txt")
        runs = out / "runs"
        if not runs.is_symlink():
            for run in runs.glob("run-*"):
                if re.fullmatch(r"run-[0-9]{3,}", run.name) and (run / "tests.txt").is_file():
                    previous.keep(run)
        first = [red for red in self._alone(self.kept) if red is not None]
        if len(first) < self.repeats:
            raise RuntimeError(f"The picked list did not run alone {self.repeats} times with a usable report")
        red = set.intersection(*first)
        flaky = set.union(*first) - red
        scopes = {test: self.scope.of(test) for test in self.order}
        loop = RepairLoop(self.order, scopes, self.kept, self.run, file_first=self.scope.pattern is None)
        repairs = loop.repair_all(red, flaky=flaky)
        repaired = loop.repaired_list()
        final = self._alone(repaired) if repaired != self.kept else [*first]
        summary = {
            "kept": len(self.kept),
            "red_alone": sorted(red),
            "red_in_some_runs": sorted(flaky),
            "repairs": [asdict(repair) for repair in repairs],
            "repaired": len(repaired),
            "final_runs": [None if result is None else sorted(result) for result in final],
            "green": len(final) == self.repeats and all(result == set() for result in final),
        }
        out.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=out) as temporary:
            staged = Path(temporary)
            write_private(staged / "repaired.txt", "".join(f"{test}\n" for test in repaired))
            write_private(staged / "repair.json", json.dumps(summary, indent=1))
            for name in ("repair.json", "repaired.txt"):
                (staged / name).replace(out / name)
        return summary


class RepairReport:
    """The summary of a repair in a few lines of Markdown."""

    def __init__(self, summary: dict[str, Any], display: Display | None = None) -> None:
        """Keep the summary written by `AloneStudy.repair`."""
        self.summary = summary
        self.display = display or Display()

    def markdown(self) -> str:
        """Write what was red, what came back and whether the repaired list is green.

        Returns:
            The report text.
        """
        summary = self.summary
        lines = [
            f"{summary['kept']} kept tests, {len(summary['red_alone'])} red alone, "
            f"{len(summary['red_in_some_runs'])} red in some runs only.",
        ]
        if summary["red_in_some_runs"]:
            lines.append("Intermittent failures do not block repair trials but still count in the final checks.")
        if summary["repairs"]:
            lines += ["", "| Red test | Candidates | Added back | Runs | Result |", "|---|---|---|---|---|"]
        for repair in summary["repairs"]:
            result = "repaired" if repair["repaired"] else "still red"
            name = self.display.cell(repair["test"], "Test")
            added = ", ".join(f"`{self.display.cell(test, 'Test')}`" for test in repair["added"]) or "nothing"
            lines.append(
                f"| `{name}` | {len(repair['candidates'])} | {added} | {repair['runs']} "
                f"| {result}{'' if repair['finished'] else ', out of runs'} |"
            )
        if summary["green"]:
            verdict = "green in every run"
        elif any(summary["final_runs"]):
            verdict = "NOT green in every run"
        else:
            verdict = "unverified because the final checks were incomplete"
        lines += ["", f"The repaired list has {summary['repaired']} tests and is {verdict}."]
        return "\n".join(lines) + "\n"
