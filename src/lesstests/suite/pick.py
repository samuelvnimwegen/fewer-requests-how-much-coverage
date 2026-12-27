"""Pick the tests of a smaller suite from a recording of any framework."""

import hashlib
import heapq
import json
import math
import re
import reprlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from lesstests.api_traffic.request_body_decompression import Brotli
from lesstests.coverage.traffic import Item
from lesstests.previous import exclusive_output
from lesstests.privacy import write_private
from lesstests.select.selection import Budget, CoverageMatrix, CoverageSelector, CoverBudget, SmallestCover
from lesstests.select.solver_results import BudgetTooSmallError, CoverSolution
from lesstests.suite.daily import DailyItems
from lesstests.suite.display import Display
from lesstests.suite.items import ItemSet, TrafficItems
from lesstests.suite.layout import SuiteParts, SuiteRecording, SuiteSource
from lesstests.suite.openapi import OpenApiRoutes

if TYPE_CHECKING:
    from lesstests.suite.checks import CheckedAnswers


@dataclass(frozen=True, slots=True)
class Pick:
    """The tests one budget keeps, in run order, with what they still reach."""

    budget: str
    tests: list[str]
    requests: int
    items: Counter[str]
    only_keep: int | None = None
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
            " Increase --solver-seconds or omit it to run without a time limit."
        )

    def to_dict(self) -> dict[str, Any]:
        """Turn the pick into JSON friendly counts.

        Returns:
            The number of tests and requests, and the kept items per family.
        """
        counts: dict[str, Any] = {
            "tests": len(self.tests),
            "requests": self.requests,
            "items": dict(sorted(self.items.items())),
        }
        if self.only_keep is not None:
            counts["only_keep"] = self.only_keep
        if self.lower_bound is not None:
            counts.update(proven=False, lower_bound=self.lower_bound, warning=self.warning)
        return counts


@dataclass(frozen=True)
class RemainingItems:
    """The tests still available and the items the required tests leave open."""

    per_test: dict[str, ItemSet]
    tests: list[str]

    def greedy(self, requests: dict[str, int]) -> list[str]:
        """Take the largest gain first, then remove redundant tests in reverse order.

        Returns:
            A cover in selection order, breaking ties by request count and test id.
        """
        witnesses: dict[Item, list[str]] = defaultdict(list)
        gains = {test: len(reached.items) for test, reached in self.per_test.items()}
        for test, reached in self.per_test.items():
            for item in reached.items:
                witnesses[item].append(test)
        queue = [(-gain, requests[test], test) for test, gain in gains.items()]
        heapq.heapify(queue)
        chosen = []
        while witnesses:
            previous, cost, test = heapq.heappop(queue)
            # Gains only fall. Refresh a stale upper bound when it reaches the front.
            if gains[test] != -previous:
                if gains[test]:
                    heapq.heappush(queue, (-gains[test], cost, test))
                continue
            chosen.append(test)
            for item in self.per_test[test].items:
                for other in witnesses.pop(item, ()):
                    gains[other] -= 1

        counts = Counter(item for test in chosen for item in self.per_test[test].items)
        keep = []
        for test in reversed(chosen):
            items = self.per_test[test].items
            if all(counts[item] > 1 for item in items):
                counts.subtract(items)
            else:
                keep.append(test)
        return keep[::-1]

    def choose(
        self, budget: Budget | CoverBudget, requests: dict[str, int], fixed: int, seconds: float | None
    ) -> CoverSolution[str]:
        """Fill the remaining places without giving credit twice for an item.

        Returns:
            The additional tests and any lower bound on their count.

        Raises:
            BudgetTooSmallError: If the listed tests and remaining checks do not fit the budget.
        """
        if isinstance(budget, CoverBudget):
            target = ItemSet(frozenset(item for reached in self.per_test.values() for item in reached.items))
            solution = SmallestCover().solve(self.per_test, requests, target, seconds=seconds)
            bound = solution.lower_bound
            if bound is None or bound >= len(solution.tests):
                return solution
            # A different cover must never hide an invalid solver result.
            if {item for t in solution.tests for item in self.per_test[t].items} != target.items:
                return solution
            alternative = self.greedy(requests)
            if not bound <= len(alternative) < len(solution.tests):
                return solution
            if sum(requests[t] for t in alternative) > sum(requests[t] for t in solution.tests):
                return solution
            return CoverSolution(alternative, bound)
        size = budget.size(len(self.tests) + fixed)
        if fixed > size:
            raise BudgetTooSmallError(
                f"{budget.label} allows {size} test{'s' if size != 1 else ''} but --keep requires {fixed} tests. "
                "Use a larger budget or cover."
            )
        matrix = CoverageMatrix(self, requests, self.tests)
        required = frozenset(item for item in matrix.items if item[0] == "check")
        return CoverSolution(CoverageSelector().select(matrix, size - fixed, required=required, seconds=seconds))


class SuitePicker:
    """Picks from the pool of a recording with the selectors of the Select step.

    The pool includes passing owners of recorded requests and passing tests with an unreadable request.
    """

    def __init__(
        self,
        recording: SuiteRecording,
        source: SuiteSource | None = None,
        *,
        checks: "CheckedAnswers | None" = None,
        openapi: OpenApiRoutes | None = None,
        solver_seconds: float | None = None,
        required_tests: frozenset[str] = frozenset(),
    ) -> None:
        """Read the items and build the pool.

        Raises:
            ValueError: For an invalid solver time limit, ambiguous ids or a listed test outside the pool.
        """
        if solver_seconds is not None and (not math.isfinite(solver_seconds) or solver_seconds <= 0):
            raise ValueError("The solver needs a positive finite number of seconds")
        self.solver_seconds = solver_seconds
        self.recording = recording
        self.parts = [p.head.tests for p in source.parts] if isinstance(source, SuiteParts) else []
        self.display = Display(recording, source) if source is not None else None
        self.traffic = TrafficItems(recording, source, checks.per_test if checks else None, openapi)
        self.checks = checks
        counts = self.traffic.counts
        self.incomplete = frozenset(self.traffic.incomplete_uploads) | frozenset(recording.incomplete_requests)
        self.automatic = self.incomplete.union(
            self.traffic.websockets, recording.unseen_websockets, recording.mixed_rows
        )
        self.tests = sorted(t for t in recording.tests if recording.passed(t) and (counts[t] or t in self.automatic))
        self.no_requests = [
            t for t in recording.tests if recording.passed(t) and not counts[t] and t not in self.automatic
        ]
        self.per_test = {test: self.traffic.per_test[test] for test in self.tests}
        self.requests = {test: counts[test] for test in self.tests}
        self.listed = required_tests
        self.required_tests = required_tests | self.automatic
        self.missing: dict[str, str] = {}
        invalid = []
        for test in sorted(required_tests.difference(self.tests)):
            if test not in recording.by_test:
                reason = "unknown test"
            elif not recording.passed(test):
                reason = recording.outcomes.get(test, "unknown outcome")
            else:
                reason = "no request"
            invalid.append(f"{test!r} ({reason})")
        if invalid:
            raise ValueError("Cannot include these --keep entries in the passing pool: " + ", ".join(invalid))
        self.remaining = self._remaining(self.required_tests)

    def _remaining(self, fixed: frozenset[str]) -> RemainingItems:
        """Subtract the coverage of the tests that must stay.

        Returns:
            The remaining candidates and uncovered items.

        Raises:
            ValueError: If duplicate ids make a required test ambiguous.
        """
        if not fixed:
            return RemainingItems(self.per_test, self.tests)
        if len(self.tests) != len(self.per_test):
            raise ValueError("The recording repeats a test id in the pool. Use unique ids with --keep.")
        covered = self.traffic.of(list(fixed)).items
        remaining = {
            test: ItemSet(reached.items - covered) for test, reached in self.per_test.items() if test not in fixed
        }
        return RemainingItems(remaining, list(remaining))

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
    def no_request_examples(self) -> str:
        """The notice followed by up to three short names that are safe to print."""
        display = self.display or Display(self.recording)
        short = reprlib.Repr(maxstring=80)
        examples = ", ".join(short.repr(display.cell(test, "Test")) for test in self.no_requests[:3])
        return f"{self.no_request_notice} {examples}"

    @property
    def target(self) -> ItemSet:
        """Every item a test of the pool reaches."""
        return self.traffic.of(self.tests)

    def pick(self, budget: Budget | CoverBudget) -> Pick:
        """Pick a cover or the share of the pool with the most items.

        Returns:
            The pick. Both selectors break a tie by the fewest requests.

        Raises:
            BudgetTooSmallError: If the required tests do not fit the budget.
            RuntimeError: If the returned cover misses any item or contradicts the solver bound.
        """
        if self.automatic and isinstance(budget, Budget) and budget.size(len(self.tests)) < len(self.required_tests):
            raise BudgetTooSmallError(
                f"{budget.label} cannot fit {len(self.required_tests)} tests required by "
                "incomplete uploads, unreadable requests, WebSockets, mixed data rows or --keep. "
                "Use a larger budget or cover."
            )
        solution = self.remaining.choose(budget, self.requests, len(self.required_tests), self.solver_seconds)
        chosen = [*solution.tests, *self.required_tests]
        lower_bound = solution.lower_bound
        if isinstance(budget, CoverBudget):
            if self.traffic.of(chosen).items != self.target.items:
                raise RuntimeError("The solver's candidate did not cover every item. No new pick was written.")
            if lower_bound is not None:
                if lower_bound > len(solution.tests):
                    raise RuntimeError("The solver returned a cover smaller than its lower bound.")
                lower_bound += len(self.required_tests)
        kept = set(chosen)
        in_order = [test for test in self.recording.tests if test in kept]
        only_keep = None
        if self.listed:
            usual = self._remaining(self.automatic).choose(
                budget, self.requests, len(self.automatic), self.solver_seconds
            )
            only_keep = len(self.listed.difference(self.automatic, usual.tests))
        requests = sum(self.requests[test] for test in chosen)
        return Pick(budget.label, in_order, requests, self.families(chosen), only_keep, lower_bound)

    def families(self, tests: list[str]) -> Counter[str]:
        """Count the items some tests reach, per family.

        Returns:
            The count per family name.
        """
        return Counter(item[0] for item in self.traffic.of(tests).items)

    @staticmethod
    def retire(out: Path) -> None:
        """Remove the picks, the order, the summary and the report of an earlier run.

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
        if previous.get("parts"):
            raise ValueError("Earlier picks cover multiple parts. Use an empty output folder.")
        for label in previous["picks"]:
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
        (out / "order.txt").unlink(missing_ok=True)
        summary.unlink()

    def reduce(
        self, budgets: list[Budget | CoverBudget], out: Path, *, report: bool = False, layout: Path | None = None
    ) -> dict[str, Any]:
        """Write one list per budget that fits, the run order and `reduction.json`, which names the missing picks.

        Returns:
            The summary that was written.

        Raises:
            ValueError: If two budgets would write the same file.
        """
        labels = [budget.label for budget in budgets]
        if len(set(labels)) != len(labels):
            raise ValueError(f"Every budget needs its own label, got {', '.join(labels)}")
        with exclusive_output(out):
            picks = []
            self.missing = {}
            for budget in budgets:
                try:
                    picks.append(self.pick(budget))
                except BudgetTooSmallError as error:
                    self.missing[budget.label] = str(error)
            return self._write_picks(out, picks, report, layout)

    def _write_picks(self, out: Path, picks: list[Pick], report: bool, layout: Path | None) -> dict[str, Any]:
        """Replace the lists and their reports together under the output lock.

        Returns:
            The summary of the new picks.
        """
        self.retire(out)
        recorded = self.recording.tests
        summary = {
            "tests": len(recorded),
            "pool": len(self.tests),
            "no_requests": len(self.no_requests),
            "not_passed": sum(not self.recording.passed(test) for test in recorded),
            "requests": self.traffic.counts.total(),
            "pool_requests": sum(self.requests.values()),
            "unowned": self.recording.unowned,
            "items": dict(sorted(self.families(self.tests).items())),
            "picks": {pick.budget: pick.to_dict() for pick in picks},
        }
        if self.missing:
            summary["missing_picks"] = self.missing
        if self.recording.source_sha256:
            summary["recording_sha256"] = self.recording.source_sha256
        elif layout is not None and layout.is_file():
            # Auto can pass the joined recording straight from memory.
            with layout.open("rb") as file:
                summary["recording_sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
        if self.parts:
            summary.update(parts=len(self.parts), unanswered=self.recording.unanswered)
        if self.traffic.unreadable:
            summary["unreadable"] = dict(sorted(self.traffic.unreadable.items()))
        if self.checks is not None:
            summary["observed_checks"] = self.families(self.tests)["check"]
        if isinstance(self.traffic.shapes, OpenApiRoutes):
            summary["routes"] = self.traffic.shapes.summary()
        if self.listed:
            summary["required_tests"] = len(self.listed)
        if self.recording.retried:
            summary["retried"] = self.recording.retried
        if self.recording.incomplete_requests:
            summary["incomplete_tests"] = len(self.incomplete)
        if self.traffic.incomplete_uploads:
            summary["incomplete_uploads"] = self.traffic.incomplete_uploads.total()
        if self.traffic.websockets:
            summary["websockets"] = self.traffic.websockets.total()
        if self.recording.unseen_websockets:
            summary["unseen_websockets"] = len(self.recording.unseen_websockets)
        if self.recording.mixed_rows:
            summary["mixed_rows"] = len(self.recording.mixed_rows)
        if layout is not None and layout.is_file() and DailyItems.available(layout):
            summary["daily"] = DailyItems.evidence(layout, self, picks)
        self._replace_lists(out, picks, json.dumps(summary, indent=1))
        if any(pick.warning for pick in picks):
            text = "# REST API cover status\n\n" + ReductionReport(summary).markdown()
            write_private(out / "reduction.md", text)
        if report:
            from lesstests.suite.report import PickReport

            PickReport(self, picks).write(out)
        return summary

    def _replace_lists(self, out: Path, picks: list[Pick], summary: str) -> None:
        """Remove the earlier lists, write the new ones in full and then move them into place.

        The summary goes first, since the next `retire` finds the lists through it. The order goes last,
        since repair needs it. So a stopped run leaves nothing that repair accepts or `retire` misses.
        """
        lists = {f"{pick.budget.rstrip('%')}.txt": pick.tests for pick in picks}
        for name in ("order.txt", *lists):
            (out / name).unlink(missing_ok=True)
        with TemporaryDirectory(dir=out, prefix=".lists-") as temp:
            whole = Path(temp)
            write_private(whole / "reduction.json", summary)
            for number, tests in enumerate(self.parts, 1):
                (whole / f"part-{number}").mkdir()
                chosen = set(tests)
                for name, kept in lists.items():
                    self._save(whole / f"part-{number}" / name, [test for test in kept if test in chosen])
                self._save(whole / f"part-{number}/order.txt", tests)
            lists["order.txt"] = self.recording.tests
            for name, tests in lists.items():
                self._save(whole / name, tests)
            for name in ["reduction.json", *(f"part-{n}" for n in range(1, len(self.parts) + 1)), *lists]:
                (whole / name).replace(out / name)

    @staticmethod
    def _save(path: Path, tests: list[str]) -> None:
        write_private(path, "".join(f"{test}\n" for test in tests))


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
        if "observed_checks" in self.summary:
            lines[1:1] = [
                "",
                f"Every pick keeps all {self.summary['observed_checks']} observed checks. See looks.md for gaps.",
            ]
        else:
            lines.insert(1, "Even 100% of recorded traffic items can miss assertions.")
        if "parts" in self.summary:
            lines.insert(
                1, f"{self.summary['parts']} parts, {self.summary['unanswered']} unanswered requests recorded."
            )
        if missed := self.summary.get("unreadable"):
            counts = ", ".join(f"{n} {label}" for label, n in missed.items())
            hint = " " + Brotli.HELP if "br" in missed else ""
            lines.insert(1, f"Could not decode {sum(missed.values())} recorded bodies ({counts}).{hint}")
        if count := self.summary.get("websockets"):
            lines.insert(1, self.websocket_notice(count))
        if count := self.summary.get("unseen_websockets"):
            lines.insert(1, self.unseen_notice(count))
        if count := self.summary.get("mixed_rows"):
            lines.insert(1, self.mixed_notice(count))
        if self.summary.get("incomplete_tests") or self.summary.get("incomplete_uploads"):
            lines.insert(
                1, self.keep_notice(self.summary.get("incomplete_uploads", 0), self.summary.get("incomplete_tests", 0))
            )
        if unowned := self.summary.get("unowned"):
            subject = "request belongs" if unowned == 1 else "requests belong"
            lines.insert(1, f"{unowned} {subject} to no test. Requests from suite setup run again with every pick.")
        for budget, pick in self.summary["picks"].items():
            kept = sum(pick["items"].values())
            lines.append(
                f"| {budget} | {self._share(pick['tests'], pool)} | {self._share(pick['requests'], requests)} "
                f"| {self._share(kept, items)} |"
            )
        missing = self.summary.get("missing_picks", {})
        lines.extend(f"| {budget} | missing | missing | missing |" for budget in missing)
        if "routes" in self.summary:
            lines.extend(OpenApiRoutes.report(self.summary["routes"]))
        if "required_tests" in self.summary:
            lines.append("")
            for budget, pick in self.summary["picks"].items():
                lines.append(
                    f"{budget} includes {pick['only_keep']} of {self.summary['required_tests']} listed tests "
                    "only because of --keep. The comparison uses the pick without the list."
                )
        for budget, reason in missing.items():
            lines.extend(["", f"No pick at {budget}. {reason}"])
        for pick in self.summary["picks"].values():
            if "warning" in pick:
                lines.extend(["", pick["warning"]])
        return "\n".join(lines) + "\n"

    @staticmethod
    def keep_notice(count: int, tests: int) -> str:
        """Explain why passing tests with incomplete requests must stay.

        Returns:
            A summary without test names.
        """
        if tests == 1:
            return "1 test had a request that could not be recorded in full. It is always kept."
        if tests:
            return f"{tests} tests had a request that could not be recorded in full. They are always kept."
        if count == 1:
            return "1 call has an incomplete upload. Its test is always kept."
        return f"{count} calls have an incomplete upload. Their tests are always kept."

    @staticmethod
    def websocket_notice(count: int) -> str:
        """Explain why passing tests with a WebSocket must stay.

        Returns:
            A summary without test names.
        """
        if count == 1:
            return "1 call opened a WebSocket. Its test is always kept."
        return f"{count} calls opened a WebSocket. Their tests are always kept."

    @staticmethod
    def unseen_notice(count: int) -> str:
        """Explain why passing tests with an unrecorded WebSocket must stay.

        Returns:
            A summary without test names.
        """
        if count == 1:
            return "1 test opened a WebSocket that went around the proxy. It is always kept."
        return f"{count} tests opened a WebSocket that went around the proxy. They are always kept."

    @staticmethod
    def mixed_notice(count: int) -> str:
        """Explain why retried tests with mixed data rows must stay.

        Returns:
            A summary without test names.
        """
        if count == 1:
            return "1 retried test does not tell which data row sent a request. It is always kept."
        return f"{count} retried tests do not tell which data row sent a request. They are always kept."

    @staticmethod
    def _share(part: int, whole: int) -> str:
        return f"{part} of {whole} ({part / whole:.1%})" if whole else "0 of 0"
