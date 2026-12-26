"""A pytest plugin that writes when every test started and ended, and how it ended.

Use `-p lesstests.suite.plugin` after installing the wheel. Without lesstests, add this folder to
`PYTHONPATH` and use `-p lesstests_marks`. Both take `--lesstests-marks marks.jsonl`. Run tests in order.
"""

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

OPTION = "--lesstests-marks"
DAILY = "--lesstests-daily"


def sources(items: list[Any]) -> dict[str, str | None]:
    """Hash each test file once, treating duplicate ids and missing files as unknown.

    Returns:
        The digest for each unambiguous node id.
    """
    files = {}
    found = {}
    for item in items:
        if item.path not in files:
            try:
                files[item.path] = hashlib.sha256(item.path.read_bytes()).hexdigest()
            except OSError:
                files[item.path] = None
        found[item.nodeid] = files[item.path] if item.nodeid not in found else None
    return found


class MarkWriter:
    """Writes one line per test: its id, its start and end on this machine's clock and its outcome."""

    def __init__(self, path: str) -> None:
        """Open the marks file, line buffered so a killed run still leaves the finished tests."""
        self._file = open(path, "w", buffering=1, encoding="utf-8")  # noqa: SIM115
        self._sources: dict[str, str | None] = {}
        self._running: dict[str, dict[str, Any]] = {}

    def pytest_collection_finish(self, session: Any) -> None:
        """Capture the file contents before the first test runs."""
        self._sources = sources(session.items) if os.getenv("LESSTESTS_SOURCES") == "1" else {}

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """Note the start, before the first fixture of the test is set up."""
        self._running[nodeid] = {"test": nodeid, "start_ns": time.time_ns(), "outcome": "passed"}
        if nodeid in self._sources:
            self._running[nodeid]["source"] = self._sources[nodeid]

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Keep the worst outcome of setup, call and teardown."""
        mark = self._running.get(report.nodeid)
        if mark is None:
            return
        if report.failed:
            mark["outcome"] = "failed"
        elif report.skipped and mark["outcome"] != "failed":
            mark["outcome"] = "skipped"

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Write the mark, after the last fixture of the test is torn down."""
        mark = self._running.pop(nodeid, None)
        if mark is not None:
            self._file.write(json.dumps({**mark, "end_ns": time.time_ns()}) + "\n")

    def pytest_unconfigure(self) -> None:
        """Close the file."""
        self._file.close()


def pytest_addoption(parser: Any) -> None:
    """Declare the recording and daily options."""
    parser.addoption(DAILY, help="leave out unchanged covered tests from a lesstests daily file")
    parser.addoption(OPTION, help="write the start, end and outcome of every test to this file")


def pytest_configure(config: Any) -> None:
    """Register the requested plugin.

    Raises:
        UsageError: For incompatible options, distributed workers or an inaccessible file.
    """
    path = config.getoption(OPTION)
    daily = config.getoption(DAILY)
    if path or daily:
        from pytest import UsageError

        if config.getoption("numprocesses", default=0) or config.getoption("dist", default="no") != "no":
            raise UsageError(f"{DAILY if daily else OPTION} needs a serial run. Disable pytest-xdist with -n 0.")
        if daily:
            if path:
                raise UsageError(f"Do not combine {DAILY} with {OPTION}.")
            from lesstests.suite.plugin.daily import Daily

            config.pluginmanager.register(Daily(Path(daily)), "lesstests-daily")
            return
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            writer = MarkWriter(path)
        except OSError as error:
            raise UsageError(f"Cannot write {OPTION} file: {error}") from error
        config.pluginmanager.register(writer, "lesstests-mark-writer")
