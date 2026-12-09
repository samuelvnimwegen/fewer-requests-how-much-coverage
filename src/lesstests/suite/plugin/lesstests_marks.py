"""A pytest plugin that writes when every test started and ended, and how it ended.

Load it with `-p lesstests_marks --lesstests-marks marks.jsonl`, with this folder on `PYTHONPATH`. It imports
nothing but the standard library, so the suite needs no `lesstests` install. Tests must run one after another.
"""

import json
import time
from typing import Any

OPTION = "--lesstests-marks"


class MarkWriter:
    """Writes one line per test: its id, its start and end on this machine's clock and its outcome."""

    def __init__(self, path: str) -> None:
        """Open the marks file, line buffered so a killed run still leaves the finished tests."""
        self._file = open(path, "w", buffering=1, encoding="utf-8")  # noqa: SIM115
        self._running: dict[str, dict[str, Any]] = {}

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """Note the start, before the first fixture of the test is set up."""
        self._running[nodeid] = {"test": nodeid, "start_ns": time.time_ns(), "outcome": "passed"}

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
    """Declare the option that names the marks file."""
    parser.addoption(OPTION, help="write the start, end and outcome of every test to this file")


def pytest_configure(config: Any) -> None:
    """Start writing when the option is given."""
    path = config.getoption(OPTION)
    if path:
        config.pluginmanager.register(MarkWriter(path), "lesstests-mark-writer")
