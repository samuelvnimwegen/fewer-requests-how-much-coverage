"""Run a picked list alone, repair its red tests and check the repaired list."""

import json
import re
import sys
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

    def __init__(
        self,
        order: list[str],
        kept: list[str],
        scope: Scope,
        run: Run,
        repeats: int = 2,
        *,
        not_counted: list[str] | None = None,
    ) -> None:
        """Keep the plan order, the picked list, the scope rule and the run function.

        The run function adds a line to `not_counted` for each run that it had to repeat.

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
        self.not_counted = [] if not_counted is None else not_counted
        self._skipped: list[str] = []

    def _alone(self, tests: list[str]) -> list[set[str] | None]:
        """Run a list the set number of times.

        Returns:
            The red tests of each run. A run that could not start is left out.
        """
        results: list[set[str] | None] = []
        before = len(self.not_counted)
        try:
            for _ in range(self.repeats):
                results.append(self.run(tests))
        except OutOfRuns:
            pass
        self._skipped = self.not_counted[before:]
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
            RuntimeError: If the picked list gave no usable report and no dropped test fixes that.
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
        kept, results = self.kept, self._alone(self.kept)
        problem = f"The picked list did not run alone {self.repeats} times with a usable report"
        search = None
        if results == [None] * self.repeats:
            print("The picked list gave no usable report. Trying it with dropped tests added back.", file=sys.stderr)
            whole = RepairLoop(self.order, dict.fromkeys([*self.order, ""], ""), kept, self.run)
            search = whole.find_report()
            if not search.repaired:
                if search.finished and search.candidates:
                    problem += " and adding dropped tests back did not help"
                raise RuntimeError(problem)
            kept = whole.repaired_list()
            results = self._alone(kept)
        first = [red for red in results if red is not None]
        # Out of runs after a search, the longer list is still worth saving.
        if len(first) < (len(results) if search else self.repeats):
            raise RuntimeError(problem)
        red = set.intersection(*first) if first else set[str]()
        flaky = set.union(*first) - red if first else set[str]()
        scopes = {test: self.scope.of(test) for test in self.order}
        loop = RepairLoop(self.order, scopes, kept, self.run, file_first=self.scope.pattern is None)
        repairs = loop.repair_all(red, flaky=flaky)
        repaired = loop.repaired_list()
        final = self._alone(repaired) if repaired != kept else [*first]
        summary = {
            "kept": len(self.kept),
            "red_alone": sorted(red),
            "red_in_some_runs": sorted(flaky),
            "repairs": [asdict(repair) for repair in repairs],
            "repaired": len(repaired),
            "final_runs": [None if result is None else sorted(result) for result in final],
            "final_runs_not_counted": self._skipped,
            "green": len(final) == self.repeats and all(result == set() for result in final),
        }
        if search:
            summary |= {"no_report_without": search.added, "report_runs": search.runs}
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

    NO_RESET = "No --before command. If the API keeps state, the checks began on what the recording left."

    def __init__(self, summary: dict[str, Any], display: Display | None = None) -> None:
        """Keep the summary written by `AloneStudy.repair`."""
        self.summary = summary
        self.display = display or Display()

    def _code(self, test: str) -> str:
        """Mark an id as code. More backticks than the id holds keep the mark whole.

        Returns:
            The id between backticks, with its credentials hidden.
        """
        text = self.display.cell(test, "Test")
        if "`" not in text:
            return f"`{text}`"
        mark = "`" * (max(map(len, re.findall("`+", text))) + 1)
        return f"{mark} {text} {mark}"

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
        if needed := summary.get("no_report_without"):
            names = ", ".join(map(self._code, needed))
            lines.append(f"The list gave no report without {names}. The repaired list has them back.")
        if summary["red_in_some_runs"]:
            lines.append("Intermittent failures do not block repair trials but still count in the final checks.")
        if summary["repairs"]:
            lines += ["", "| Red test | Candidates | Added back | Runs | Result |", "|---|---|---|---|---|"]
        for repair in summary["repairs"]:
            result = "repaired" if repair["repaired"] else "still red"

            # A table row splits at a bar, even inside code.
            name, *added = (self._code(test).replace("|", r"\|") for test in [repair["test"], *repair["added"]])
            lines.append(
                f"| {name} | {len(repair['candidates'])} | {', '.join(added) or 'nothing'} | {repair['runs']} "
                f"| {result}{'' if repair['finished'] else ', out of runs'} |"
            )
        if summary["green"]:
            verdict = "green in every run"
        elif any(summary["final_runs"]):
            verdict = "NOT green in every run"
        else:
            verdict = "unverified because the final checks were incomplete"
        if skipped := len(summary.get("final_runs_not_counted", ())):
            if summary["green"]:
                verdict = f"green in {len(summary['final_runs'])} of {len(summary['final_runs']) + skipped} runs"
            verdict += f", {skipped} run{'s' * (skipped > 1)} did not count"
        lines += ["", f"The repaired list has {summary['repaired']} tests and is {verdict}."]
        return "\n".join(lines) + "\n"
