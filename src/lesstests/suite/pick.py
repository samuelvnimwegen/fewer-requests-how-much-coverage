"""Pick the tests of a smaller suite from a recording of any framework."""

import json
import math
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
    lower_bound: int | None = None

    @property
    def warning(self) -> str:
        """Explain an unfinished cover without claiming a minimum."""
        if self.lower_bound is None:
            return ""
        found = len(self.tests)
        tests = "test" if found == 1 else "tests"
        verb = "is" if self.lower_bound == 1 else "are"
        note = " The request count may still improve." if found == self.lower_bound else ""
        return (
            "Solver time limit reached. Cover not proven smallest. "
            f"{found} {tests} found, at least {self.lower_bound} {verb} needed.{note}"
        )

    def to_dict(self) -> dict[str, Any]:
        """Turn the pick into JSON friendly counts.

        Returns:
            The number of tests and requests, and the kept items per family.
        """
        data: dict[str, Any] = {
            "tests": len(self.tests),
            "requests": self.requests,
            "items": dict(sorted(self.items.items())),
        }
        if self.lower_bound is not None:
            data.update(proven=False, lower_bound=self.lower_bound, warning=self.warning)
        return data


class SuitePicker:
    """Picks from the pool of a recording with the selectors of the Select step.

    The pool holds the tests that passed and own at least one request. A test with no request has no items, so
    no pick could ever want it.
    """

    def __init__(self, recording: SuiteRecording, *, solver_seconds: float | None = None) -> None:
        """Read the items and build the pool.

        Raises:
            ValueError: If the solver time limit is invalid.
        """
        if solver_seconds is not None and (not math.isfinite(solver_seconds) or solver_seconds <= 0):
            raise ValueError("The solver needs a positive finite number of seconds")
        self.solver_seconds = solver_seconds
        self.recording = recording
        self.traffic = TrafficItems(recording)
        counts = recording.requests
        self.tests = sorted(test for test in recording.tests if counts[test] > 0 and recording.passed(test))
        self.per_test = {test: self.traffic.per_test[test] for test in self.tests}
        self.requests = {test: counts[test] for test in self.tests}

    @property
    def target(self) -> ItemSet:
        """Every item a test of the pool reaches."""
        return self.traffic.of(self.tests)

    def pick(self, budget: Budget | CoverBudget) -> Pick:
        """Pick a cover or the share of the pool with the most items.

        Returns:
            The pick. Both selectors break a tie by the fewest requests.

        Raises:
            RuntimeError: If the returned cover misses any item or contradicts the solver bound.
        """
        lower_bound = None
        if isinstance(budget, CoverBudget):
            target = self.target
            solution = SmallestCover().solve(self.per_test, self.requests, target, seconds=self.solver_seconds)
            chosen, lower_bound = solution.tests, solution.lower_bound
            if self.traffic.of(chosen).items != target.items:
                raise RuntimeError("The solver's candidate did not cover every item. No new pick was written.")
            if lower_bound is not None and lower_bound > len(chosen):
                raise RuntimeError("The solver returned a cover smaller than its lower bound.")
        else:
            matrix = CoverageMatrix(self, self.requests, self.tests)
            chosen = CoverageSelector().select(matrix, budget.size(len(self.tests)), seconds=self.solver_seconds)
        kept = set(chosen)
        in_order = [test for test in self.recording.tests if test in kept]
        return Pick(
            budget.label, in_order, sum(self.requests[test] for test in chosen), self.families(chosen), lower_bound
        )

    def families(self, tests: list[str]) -> Counter[str]:
        """Count the items some tests reach, per family.

        Returns:
            The count per family name.
        """
        return Counter(item[0] for item in self.traffic.of(tests).items)

    @staticmethod
    def _retire(out: Path, current: set[str]) -> None:
        """Remove obsolete lists named by the previous reduction and its optional report.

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
        status = out / "reduction.md"
        if status.is_file() and not status.is_symlink():
            with status.open("rb") as stream:
                if stream.readline(64).strip() == b"# REST API cover status":
                    status.unlink()
        markdown = out / "report.md"
        if markdown.is_file() and not markdown.is_symlink():
            with markdown.open("rb") as stream:
                if stream.readline(64).strip() == b"# REST API test reduction":
                    for name in ("report.md", "report.html", "limits.json"):
                        (out / name).unlink(missing_ok=True)

    def reduce(self, budgets: list[Budget | CoverBudget], out: Path, *, report: bool = False) -> dict[str, Any]:
        """Pick at every budget and write one list per budget, the run order and `reduction.json`.

        Returns:
            The summary that was written.
        """
        out.mkdir(parents=True, exist_ok=True)
        picks = [self.pick(budget) for budget in budgets]
        self._retire(out, {pick.budget for pick in picks})
        for pick in picks:
            (out / f"{pick.budget.rstrip('%')}.txt").write_text("".join(f"{test}\n" for test in pick.tests), "utf-8")
        recorded = self.recording.tests
        (out / "order.txt").write_text("".join(f"{test}\n" for test in recorded), "utf-8")
        summary = {
            "tests": len(recorded),
            "pool": len(self.tests),
            "not_passed": sum(not self.recording.passed(test) for test in recorded),
            "requests": len(self.recording.calls),
            "pool_requests": sum(self.requests.values()),
            "unowned": self.recording.unowned,
            "items": dict(sorted(self.families(self.tests).items())),
            "picks": {pick.budget: pick.to_dict() for pick in picks},
        }
        (out / "reduction.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        if any(pick.warning for pick in picks):
            text = "# REST API cover status\n\n" + ReductionReport(summary).markdown()
            (out / "reduction.md").write_text(text, encoding="utf-8")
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
        for pick in self.summary["picks"].values():
            if "warning" in pick:
                lines.extend(["", pick["warning"]])
        return "\n".join(lines) + "\n"

    @staticmethod
    def _share(part: int, whole: int) -> str:
        return f"{part} of {whole} ({part / whole:.1%})" if whole else "0 of 0"
