"""A pytest plugin that writes when every test started and ended, and how it ended.

Use `-p lesstests.suite.plugin` after installing the wheel. Without lesstests, add this folder to
`PYTHONPATH` and use `-p lesstests_marks`. Both take `--lesstests-marks marks.jsonl`. Run tests in order.
"""

import contextlib
import json
import os
import stat
import time
from pathlib import Path
from typing import Any

OPTION = "--lesstests-marks"


class MarkWriter:
    """Writes one line per test: its id, its start and end on this machine's clock and its outcome."""

    def __init__(self, path: str) -> None:
        """Open the marks file, line buffered so a killed run still leaves the finished tests."""
        # This plugin can run on a machine without the rest of the package.
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        self._file = os.fdopen(os.open(path, flags, 0o600), "w", buffering=1, encoding="utf-8")
        if hasattr(os, "fchmod") and stat.S_ISREG(os.fstat(self._file.fileno()).st_mode):
            with contextlib.suppress(PermissionError):
                os.fchmod(self._file.fileno(), 0o600)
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
    """Start writing when the option is given.

    Raises:
        UsageError: If distributed workers are active or the marks file cannot be opened.
    """
    path = config.getoption(OPTION)
    if path:
        from pytest import UsageError

        if config.getoption("numprocesses", default=0) or config.getoption("dist", default="no") != "no":
            raise UsageError(f"{OPTION} needs a serial run. Disable pytest-xdist with -n 0.")
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            writer = MarkWriter(path)
        except OSError as error:
            raise UsageError(f"Cannot write {OPTION} file: {error}") from error
        config.pluginmanager.register(writer, "lesstests-mark-writer")
