"""Explain a suite pick using only the recorded traffic."""

import html
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import numpy as np
from scipy.optimize import Bounds, milp

from lesstests.coverage.traffic import Item
from lesstests.privacy import private_file, write_private
from lesstests.select.selection import CoverageMatrix, SmallestCover
from lesstests.select.solver_constraints import BudgetConstraints
from lesstests.select.solver_results import CoverTimeoutError
from lesstests.suite.display import Display
from lesstests.suite.items import ItemSet
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.openapi import OpenApiRoutes
from lesstests.suite.pick import Pick, ReductionReport, SuitePicker

FAMILIES = {
    "operation": "Operation",
    "status": "Operation and status",
    "parameter": "Query parameter",
    "answer": "Response field",
    "check": "Observed check",
    "commands": "Command",
    "modes": "Mode",
    "fields": "Request field",
    "readbacks": "Field read back",
}


@dataclass
class FamilyLimit:
    """The best possible coverage of one family, ignoring all the others."""

    per_test: dict[str, ItemSet]
    requests: dict[str, int]
    seconds: float | None = None

    @cached_property
    def target(self) -> ItemSet:
        """All items in the family."""
        return ItemSet(frozenset(item for reached in self.per_test.values() for item in reached.items))

    @cached_property
    def minimum(self) -> int | None:
        """How many tests are needed for every item in this family."""
        try:
            solution = SmallestCover().solve(self.per_test, self.requests, self.target, seconds=self.seconds)
        except CoverTimeoutError:
            return None
        return len(solution.tests) if solution.lower_bound is None else None

    def lost(self, size: int) -> int | None:
        """Count how many items even the best pick of this size misses.

        Returns:
            The smallest possible loss in this family or None at the time limit.

        Raises:
            RuntimeError: If the solver cannot establish the limit.
        """
        if self.minimum is None:
            return None
        if size >= self.minimum:
            return 0
        matrix = CoverageMatrix(self, self.requests, self.per_test)
        tests, items = len(matrix.tests), len(matrix.items)
        # Only the first objective of selection matters here. An approximate bound could overstate the loss.
        options = {"mip_rel_gap": 0.0}
        if self.seconds is not None:
            options["time_limit"] = self.seconds
        result = milp(
            np.r_[np.zeros(tests), -np.ones(items)],
            constraints=BudgetConstraints.build(matrix.tests, matrix.reaches, items, size).rows,
            integrality=np.r_[np.ones(tests), np.zeros(items)],
            bounds=Bounds(0, 1),
            options=options,
        )
        if self.seconds is not None and getattr(result, "status", None) == 1:
            return None
        if not result.success:
            raise RuntimeError(f"Could not determine the budget limit: {result.message}")
        return items - round(-result.fun)


class Document:
    """Write the same headings, text and tables to Markdown and standalone HTML."""

    def __init__(self, recording: SuiteRecording, display: Display | None = None) -> None:
        """Start a document with no external resources."""
        self.display = display or Display(recording)
        self.markdown: list[str] = []
        self.html = [
            '<!doctype html><html lang="en"><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            "<title>REST API test reduction</title><style>",
            "body{font:1rem/1.5 system-ui;color:#17283d;max-width:70rem;margin:auto;padding:1rem}",
            "h2{border-top:2px solid #19766a;padding-top:1rem;margin-top:2rem}",
            "div{overflow:auto}table{border-collapse:collapse;width:100%;font-size:.92rem}",
            "th,td{text-align:left;vertical-align:top;padding:.5rem;overflow-wrap:anywhere;min-width:5rem}",
            "th{background:#19344a;color:white}tr:nth-child(even){background:#eff5f5}",
            "</style><body><main>",
        ]

    def text(self, value: str, level: int = 0) -> None:
        """Add a paragraph or a heading."""
        value = self.display.cell(value, "Text")
        tag = f"h{level}" if level else "p"
        self.html.append(f"<{tag}>{html.escape(value)}</{tag}>")
        self.markdown.extend([("#" * level + " " if level else "") + value, ""])

    def table(self, headers: list[str], rows: Iterable[Iterable[object]]) -> None:
        """Escape runner ids and traffic values before writing them into either format."""
        self.html.append("<div><table><thead><tr>" + "".join(f"<th>{h}</th>" for h in headers) + "</tr></thead><tbody>")
        self.markdown.extend(["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"])
        for row in rows:
            cells = [
                html.escape(self.display.cell(cell, column), quote=False).replace("\n", r"\n").replace("\r", r"\r")
                for column, cell in zip(headers, row, strict=True)
            ]
            self.html.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>")
            escaped = [re.sub(r"([\\|`*\[\]~])", r"\\\1", cell) for cell in cells]
            self.markdown.append("| " + " | ".join(escaped) + " |")
        self.html.append("</tbody></table></div>")
        self.markdown.append("")

    def save(self, out: Path) -> None:
        """Write both files in the pick folder."""
        for name, lines in (("report.md", self.markdown), ("report.html", [*self.html, "</main></body></html>"])):
            with private_file(out / name) as file:
                file.reconfigure(errors="backslashreplace")
                file.write("\n".join(lines))


class PickReport:
    """Explain what the picks keep, who still covers each dropped test and what is lost."""

    def __init__(self, picker: SuitePicker, picks: list[Pick]) -> None:
        """Reuse the actual picks, including the solver's choice among ties."""
        self.picker = picker
        self.picks = picks
        self.document = Document(picker.recording, picker.display)
        self.target = picker.target.items
        self.counts = Counter(item[0] for item in self.target)
        self.limits: dict[str, FamilyLimit] = {}

    def write(self, out: Path) -> None:
        """Save the explanation and the budget limits next to the pick lists."""
        doc = self.document
        recording = self.picker.recording
        pool = len(self.picker.tests)
        requests = sum(self.picker.requests.values())
        doc.text("REST API test reduction", 1)
        doc.text(
            f"{len(recording.tests)} recorded tests account for {self.picker.traffic.counts.total()} requests. "
            f"The proxy counted {recording.unowned} outside all tests. "
            f"Only passing tests with requests enter the pool ({pool} tests, {requests} requests)."
        )
        doc.text(
            "A smaller suite can miss bugs even if it keeps all recorded traffic items. "
            "Tests with the same traffic can have different assertions. Inferred routes can group different paths."
        )
        doc.text(
            "Counts compare each pick with the pool before any repair. "
            "The first test to run a shared login gets credit for its request and items, "
            "so the login can move to another test in a pick and cause more requests than the table shows. "
            "An item is one observed fact, such as a status on a route or a field in a response."
            + (
                ""
                if self.picker.solver_seconds is not None
                else " The cover uses the fewest tests that keep every item."
            )
        )
        doc.table(
            ["Pick", "Tests kept", "Requests kept", "Items kept"],
            [
                [
                    p.budget,
                    f"{len(p.tests)} of {pool}",
                    f"{p.requests} of {requests}",
                    f"{p.items.total()} of {len(self.target)}",
                ]
                for p in self.picks
            ]
            + [[budget, "missing", "missing", "missing"] for budget in self.picker.missing],
        )
        shapes = self.picker.traffic.shapes
        if isinstance(shapes, OpenApiRoutes):
            for line in shapes.report(shapes.summary()):
                if line:
                    doc.text(line.removeprefix("* "))
        if self.picker.checks is not None:
            doc.text(
                f"Every pick keeps all {self.counts['check']} observed checks. "
                "These are changes that made a test fail. See looks.md for gaps and excluded tests. "
                "A failure can come from setup or parsing. The minimum loss for each family considers it alone."
            )
        if websockets := self.picker.traffic.websockets.total():
            doc.text(ReductionReport.websocket_notice(websockets))
        if recording.unseen_websockets:
            doc.text(ReductionReport.unseen_notice(len(recording.unseen_websockets)))
        if recording.mixed_rows:
            doc.text(ReductionReport.mixed_notice(len(recording.mixed_rows)))
        if self.picker.incomplete:
            tests = len(self.picker.incomplete) if recording.incomplete_requests else 0
            doc.text(ReductionReport.keep_notice(self.picker.traffic.incomplete_uploads.total(), tests))
        if self.picker.no_requests:
            doc.text(self.picker.no_request_notice)
        doc.text(
            "Use lesstests why with a test id to inspect its coverage. "
            "Run lesstests repair on fresh state before relying on the pick."
        )
        for budget, reason in self.picker.missing.items():
            doc.text(f"No pick at {budget}. {reason}")
        self._excluded()
        self._unique()
        limits: dict[str, Any] = {}
        for pick in self.picks:
            heading = "Cover" if pick.warning else "Smallest cover"
            doc.text(f"Pick at {pick.budget}" if pick.budget != "cover" else heading, 2)
            if pick.warning:
                doc.text(pick.warning)
            if pick.only_keep is not None:
                doc.text(
                    f"This pick keeps {pick.only_keep} of {len(self.picker.listed)} listed tests "
                    "only because of --keep. The comparison uses the pick without the list at this budget. "
                    "Ties can give other picks. All limits below include the listed tests."
                )
            if pick.budget != "cover":
                limits[pick.budget] = self._budget(pick)
            self._dropped(pick)
        doc.save(out)
        write_private(out / "limits.json", json.dumps(limits, indent=1))

    def _excluded(self) -> None:
        recording = self.picker.recording
        excluded = [test for test in recording.tests if test not in self.picker.per_test]
        self.document.text("Tests outside the pool", 2)
        if not excluded:
            self.document.text("Every test passed and sent a request.")
            return
        self.document.table(
            ["Test", "Outcome", "Requests"],
            ([test, recording.outcomes.get(test, "unknown"), self.picker.traffic.counts[test]] for test in excluded),
        )

    @staticmethod
    def item_cells(item: Item) -> list[str]:
        """Describe an item as it appears in the report.

        Returns:
            The family label, operation or collection and detail.
        """
        family, operation, *details = item
        if family == "check":
            status, command, path, change = details
            details = [status, change, path]
            if command != "null":
                details.append(f"command={command}")
        return [FAMILIES[family], operation, " ".join(details)]

    def _unique(self) -> None:
        doc = self.document
        doc.text("Items reached by only one test in the pool", 2)
        counts = Counter(item for reached in self.picker.per_test.values() for item in reached.items)
        if 1 not in counts.values():
            doc.text("No item has just one test.")
            return
        doc.text("Only the named test reached that item in the recording.")
        doc.table(
            ["Only test", "Item", "Operation or collection", "Detail"],
            (
                [test, *self.item_cells(item)]
                for test, reached in self.picker.per_test.items()
                for item in sorted(reached.items)
                if counts[item] == 1
            ),
        )

    def _dropped(self, pick: Pick) -> None:
        doc = self.document
        doc.text("Operations and status codes of dropped tests", 3)
        kept = set(pick.tests)
        dropped = [test for test in self.picker.per_test if test not in kept]
        if not dropped:
            doc.text("No tests dropped from the pool.")
            return
        owners: dict[Item, str] = {}
        for test in pick.tests:
            for item in self.picker.per_test[test].items:
                if item[0] == "status":
                    owners.setdefault(item, test)
        doc.text("Each row names the first kept test with the same operation and status. Lost means none remains.")
        doc.table(
            ["Dropped test", "Operation", "Status", "Kept test"],
            (
                [test, *item[1:], owners.get(item, "Lost")]
                for test in dropped
                for item in sorted(self.picker.per_test[test].items)
                if item[0] == "status"
            ),
        )

    def _budget(self, pick: Pick) -> dict[str, Any]:
        """Compare loss in the actual pick with loss forced by its size.

        Returns:
            The per family limits and the actual lost items.
        """
        doc = self.document
        size = len(pick.tests)
        missing = sorted(self.target - self.picker.traffic.of(pick.tests).items)
        minimum = self._cover_size
        fixed = len(self.picker.required_tests)
        needed = (
            f"In the recording, keeping every item takes {minimum} {'test' if minimum == 1 else 'tests'}."
            if minimum is not None
            else "The minimum size is unknown."
        )
        doc.text(
            f"This pick keeps {size} of {len(self.picker.tests)} tests. {needed} This pick loses {len(missing)} items."
        )
        doc.text(
            "Minimum loss is how many items any pick of this size must lose in that row. "
            "Different rows may need different picks. The last column shows what this pick lost."
        )
        rows = []
        families = {}
        for family, label in FAMILIES.items():
            total = self.counts[family]
            if not total:
                continue
            if family not in self.limits:
                subset = {
                    test: ItemSet(frozenset(item for item in reached.items if item[0] == family))
                    for test, reached in self.picker.remaining.per_test.items()
                }
                self.limits[family] = FamilyLimit(subset, self.picker.requests, self.picker.solver_seconds)
            limit = self.limits[family]
            lost = total - pick.items[family]
            forced = limit.lost(size - fixed)
            minimum_for_family = fixed + limit.minimum if limit.minimum is not None else None
            rows.append(
                [
                    label,
                    total,
                    minimum_for_family if minimum_for_family is not None else "Unknown",
                    forced if forced is not None else "Unknown",
                    lost,
                ]
            )
            families[family] = {
                "total": total,
                "tests_for_all": minimum_for_family,
                "minimum_loss": forced,
                "lost": lost,
            }
        if rows:
            doc.table(["Item", "Total", "Tests for all", "Minimum loss", "Actual loss"], rows)
            if any("Unknown" in row for row in rows):
                doc.text("Unknown means the solver did not prove a minimum within the time limit.")
        if missing:
            doc.text("Items missing from this pick", 3)
            doc.table(["Item", "Operation or collection", "Detail"], (self.item_cells(item) for item in missing))
        return {"tests": size, "tests_for_all": minimum, "families": families, "lost_items": missing}

    @cached_property
    def _cover_size(self) -> int | None:
        for pick in self.picks:
            if pick.budget == "cover":
                return len(pick.tests) if pick.lower_bound is None else None
        limit = FamilyLimit(self.picker.remaining.per_test, self.picker.requests, self.picker.solver_seconds)
        return len(self.picker.required_tests) + limit.minimum if limit.minimum is not None else None


class PickExplanation:
    """Compare one test with the actual ids saved by reduce."""

    def __init__(self, picker: SuitePicker, kept: list[str]) -> None:
        """Use the same display and item sets as the reduction report."""
        self.picker = picker
        self.kept = kept
        self.display = picker.display or Display(picker.recording)

    def _cell(self, value: str, column: str = "Test") -> str:
        """Hide private values and escape control characters.

        Returns:
            One printable cell.
        """
        text = self.display.cell(value, column)
        return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)

    def show(self, query: str, calls: Iterable[Call]) -> None:
        """List the calls and up to three other kept tests per item.

        Raises:
            ValueError: If the test id is missing or ambiguous.
        """
        recording = self.picker.recording
        matches = (
            [query]
            if query in recording.tests
            else [test for test in recording.tests if query in test or query in unquote(test)]
        )
        if not matches:
            raise ValueError("No test matches that id.")
        if len(matches) > 1:
            raise ValueError("Several tests match. Give a longer id.\n" + "\n".join(map(self._cell, matches)))
        test = matches[0]
        kept = test in self.kept
        if test not in self.picker.per_test:
            reason = "no requests" if recording.passed(test) else self._cell(recording.outcomes.get(test, "unknown"))
            print(f"Outside the pool ({reason})", self._cell(test))
        else:
            print("Kept" if kept else "Dropped", self._cell(test))
            items = self.picker.per_test[test].items
            shared: set[Item] = set()
            for other in self.kept:
                if other != test:
                    shared.update(items.intersection(self.picker.per_test[other].items))
            unmatched = len(items) - len(shared)
            count = self.picker.traffic.counts[test]
            print(f"{count} {'request' if count == 1 else 'requests'}, {len(items)} recorded items.")
            if kept:
                print(f"Items unique to this test in the pick: {unmatched}")
            elif unmatched:
                print(f"Recorded items lost from this test: {unmatched}")
            else:
                print("Kept tests cover every recorded item of this test.")
            print("Recorded items can overlap even when assertions differ.")
        if test in recording.incomplete_requests:
            print("Every pick keeps this test because a request could not be recorded in full.")
        elif test in self.picker.incomplete:
            print("Every pick keeps this test because it has an incomplete upload.")
        elif test in recording.unseen_websockets:
            print("Every pick keeps this test because it opened a WebSocket that went around the proxy.")
        elif test in recording.mixed_rows:
            print("Every pick keeps this test because a retry does not tell which data row sent a request.")
        elif test in self.picker.automatic:
            print("Every pick keeps this test because it opened a WebSocket.")
        for index, call in enumerate((c for c in calls if c.test == test), 1):
            status = call.status if call.status is not None else "no answer"
            print(f"{index}.", self._cell(self.picker.traffic.shapes.operation(call), "Operation"), status)
        if test not in self.picker.per_test:
            return
        for item in sorted(self.picker.per_test[test].items):
            owners = [t for t in self.kept if t != test and item in self.picker.per_test[t].items]
            label, operation, details = PickReport.item_cells(item)
            names = ", ".join(map(self._cell, owners[:3]))
            if len(owners) > 3:
                names += f" (+{len(owners) - 3} more)"
            result = names or ("Only here" if kept else "Lost")
            description = f"{label} {self._cell(operation, 'Operation')} {self._cell(details, 'Detail')}".rstrip()
            print(description, "=>", result)
