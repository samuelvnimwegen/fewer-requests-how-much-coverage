"""A pytest plugin that writes when every test started and ended, and how it ended.

Use `-p lesstests.suite.plugin` after installing the wheel. Without lesstests, add this folder to
`PYTHONPATH` and use `-p lesstests_marks`. Both take `--lesstests-marks marks.jsonl`. Run tests in order.
"""

import hashlib
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

OPTION = "--lesstests-marks"


class LogStatus:
    """Track complete writes without changing the raw log format."""

    def __init__(self, path: Path) -> None:
        """Track the rows of one log."""
        self.path = path.with_name(path.name + ".status")
        self.count = 0
        self.digest = hashlib.sha256()

    def start(self) -> None:
        """Invalidate an earlier finish before opening the log."""
        self.path.write_text("started\n", encoding="utf-8")

    def record(self, line: str) -> str:
        """Count each row as it passes.

        Returns:
            The same line.
        """
        self.count += 1
        self.digest.update(line.encode("utf-8"))
        return line

    def _end(self) -> str:
        return f"complete {self.count} {self.digest.hexdigest()}\n"

    def finish(self) -> None:
        """Publish the count only after the log has closed."""
        with self.path.open("a", encoding="utf-8") as file:
            file.write(self._end())

    @classmethod
    def rows(cls, path: Path) -> Iterator[dict[str, Any]]:
        """Read a log, including older files without a status.

        Yields:
            One row at a time.

        Raises:
            ValueError: If the writer did not finish or the file changed.
        """
        status = cls(path)
        tracked = status.path.exists()
        with path.open(encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    yield json.loads(status.record(line) if tracked else line)
        if tracked and status.path.read_text(encoding="utf-8") != "started\n" + status._end():
            raise ValueError(
                f"{path.name} does not match {status.path.name}. The writer may have been interrupted, "
                "the disk may have filled up or the files came from different runs. Record again in a fresh folder."
            )


class MarkWriter:
    """Writes one line per test: its id, its start and end on this machine's clock and its outcome."""

    def __init__(self, path: str) -> None:
        """Open the marks file, line buffered so a killed run still leaves the finished tests."""
        self._status = LogStatus(Path(path))
        self._status.start()
        self._complete = False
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
            self._file.write(self._status.record(json.dumps({**mark, "end_ns": time.time_ns()}) + "\n"))

    def pytest_sessionfinish(self, exitstatus: int) -> None:
        """Accept passing, failing and empty suites, but never an interrupted run."""
        self._complete = exitstatus in (0, 1, 5) and not self._running

    def pytest_unconfigure(self) -> None:
        """Close the file."""
        self._file.close()
        if self._complete:
            self._status.finish()


def pytest_addoption(parser: Any) -> None:
    """Declare the option that names the marks file."""
    parser.addoption(OPTION, help="write the start, end and outcome of every test to this file")


def pytest_configure(config: Any) -> None:
    """Start writing when the option is given.

    Raises:
        UsageError: If the marks file cannot be opened.
    """
    path = config.getoption(OPTION)
    if path:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            writer = MarkWriter(path)
        except OSError as error:
            from pytest import UsageError

            raise UsageError(f"Cannot write {OPTION} file: {error}") from error
        config.pluginmanager.register(writer, "lesstests-mark-writer")
