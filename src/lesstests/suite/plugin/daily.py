"""Deselect only covered pytest nodes in the current collection."""

import json
import time
from pathlib import Path
from typing import Any

import pytest

from .lesstests_marks import sources


class Daily:
    """A serial pytest run with a previously reviewed pick."""

    def __init__(self, path: Path) -> None:
        """Load the plan.

        Raises:
            UsageError: If the plan is missing or malformed.
        """
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
            self.recorded = plan["recorded"]
            self.sources = plan["sources"]
            self.dropped = plan["dropped"]
            if (
                plan["version"] != 1
                or not isinstance(self.recorded, int)
                or not isinstance(self.sources, dict)
                or not isinstance(self.dropped, dict)
                or any(
                    test not in self.sources
                    or not isinstance(owners, list)
                    or not owners
                    or any(owner in self.dropped or owner not in self.sources for owner in owners)
                    for test, owners in self.dropped.items()
                )
            ):
                raise pytest.UsageError(f"Invalid daily plan {path}")
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise pytest.UsageError(f"Cannot read daily plan {path}: {error}") from error
        self.left = self.changed = 0
        self.ran: set[str] = set()
        self.required: set[str] = set()
        self.passed: dict[str, set[str]] = {}

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config: Any, items: list[Any]) -> None:
        """Use only witnesses that survived other collection filters."""
        current = sources(items)
        same = {test for test, digest in current.items() if digest and digest == self.sources.get(test)}
        self.changed = sum(item.nodeid not in same for item in items)
        omitted = []
        remaining = []
        for item in items:
            owners = self.dropped.get(item.nodeid)
            if item.nodeid in same and owners and same.issuperset(owners):
                omitted.append(item)
                self.required.update(owners)
            else:
                remaining.append(item)
        self.left = len(omitted)
        if omitted:
            config.hook.pytest_deselected(items=omitted)
            items[:] = remaining

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Count executed tests once and check only the latest attempt."""
        if report.failed or (report.when == "call" and not report.skipped):
            self.ran.add(report.nodeid)
        if report.when == "setup":
            self.passed.pop(report.nodeid, None)
        if report.nodeid in self.required and report.passed:
            self.passed.setdefault(report.nodeid, set()).add(report.when)

    def pytest_sessionfinish(self, session: Any) -> None:
        """Refuse a green run if a covering test was skipped."""
        complete = {"setup", "call", "teardown"}
        missing = any(self.passed.get(test) != complete for test in self.required)
        if not session.exitstatus and not session.config.option.collectonly and missing:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            print("A covering test did not run to completion. Run the full suite without --lesstests-daily.")

    def pytest_terminal_summary(self, terminalreporter: Any) -> None:
        """Show the age and size of the daily run."""
        age = max(0, int(time.time()) - self.recorded)
        terminalreporter.write_line(
            f"lesstests: {len(self.ran)} ran, {self.left} left out, {self.changed} new or changed, "
            f"recording {age // 86400}d {age // 3600 % 24}h old"
        )
