"""A pytest plugin that writes when every test started and ended, and how it ended.

Use `-p lesstests.suite.plugin` after installing the wheel. Without lesstests, add this folder to
`PYTHONPATH` and use `-p lesstests_marks`. Both take `--lesstests-marks marks.jsonl`.
"""

import hashlib
import json
import os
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


class WorkerLog:
    """Finish the shared marks file once, on the xdist controller."""

    def __init__(self, path: Path) -> None:
        """Invalidate the previous run before workers start."""
        self.path = path
        self.status = LogStatus(path)
        self.status.start()
        self.completed = 0
        self.retrying: set[str] = set()
        self.lost = False
        path.write_text("", encoding="utf-8")

    def pytest_testnodedown(self, error: object) -> None:
        """A lost worker and a red test can both give pytest exit code one."""
        if error is not None:
            self.lost = True

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """A new attempt replaces the one that asked for a retry."""
        self.retrying.discard(nodeid)

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Ignore attempts that pytest will run again."""
        if report.outcome == "rerun":
            self.retrying.add(report.nodeid)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Count only attempts that wrote a final result."""
        if nodeid not in self.retrying:
            self.completed += 1

    def pytest_sessionfinish(self, exitstatus: int) -> None:
        """Check that all reported tests left a mark before publishing a finish."""
        if self.lost or self.retrying or exitstatus not in (0, 1, 5):
            return
        with self.path.open(encoding="utf-8") as file:
            for line in file:
                self.status.record(line)
        if self.status.count == self.completed:
            self.status.finish()


class MarkWriter:
    """Writes one line per test: its id, its start and end on this machine's clock and its outcome."""

    def __init__(self, path: str, worker: str | None = None) -> None:
        """Open the marks file, line buffered so a killed run still leaves the finished tests."""
        self._worker = worker
        self._file = open(path, "a" if worker else "w", buffering=1, encoding="utf-8")  # noqa: SIM115
        self._running: dict[str, dict[str, Any]] = {}

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """Note the start, before the first fixture of the test is set up."""
        self._running[nodeid] = {"test": nodeid, "start_ns": time.time_ns(), "outcome": "passed"}

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Keep the worst outcome of setup, call and teardown."""
        mark = self._running.get(report.nodeid)
        if mark is None:
            return
        if report.outcome == "rerun":
            del self._running[report.nodeid]
        elif report.failed:
            mark["outcome"] = "failed"
        elif report.skipped and mark["outcome"] != "failed":
            mark["outcome"] = "skipped"

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Write the mark, after the last fixture of the test is torn down."""
        mark = self._running.pop(nodeid, None)
        if mark is not None:
            mark["end_ns"] = time.time_ns()
            if self._worker is None:
                self._file.write(json.dumps(mark) + "\n")
                return
            import fcntl

            mark["worker"] = self._worker
            fcntl.flock(self._file, fcntl.LOCK_EX)
            try:
                self._file.write(json.dumps(mark) + "\n")
            finally:
                fcntl.flock(self._file, fcntl.LOCK_UN)

    def pytest_unconfigure(self) -> None:
        """Close the file."""
        self._file.close()


def pytest_addoption(parser: Any) -> None:
    """Declare the option that names the marks file."""
    parser.addoption(OPTION, help="write the start, end and outcome of every test to this file")
    parser.addoption("--lesstests-urls", help="proxy URLs for the controller and each local xdist worker")
    parser.addoption("--lesstests-url-env", default="API_URL", help="variable the suite reads for its API URL")


def pytest_load_initial_conftests(early_config: Any) -> None:
    """Set the API URL before pytest imports the project's first conftest.

    Raises:
        UsageError: If the worker has no dedicated proxy.
    """
    options = early_config.known_args_namespace
    if not options.lesstests_marks or not options.lesstests_urls:
        return
    from pytest import UsageError

    urls = options.lesstests_urls.split(",")
    workers = {f"gw{index}": url for index, url in enumerate(urls[1:])}
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if len(set(urls)) != len(urls) or not all(urls) or (worker and worker not in workers):
        raise UsageError("Use the distinct proxy URLs printed by watch for each xdist worker.")
    os.environ[options.lesstests_url_env] = workers[worker] if worker else urls[0]


def pytest_configure(config: Any) -> None:
    """Start writing when the option is given.

    Raises:
        UsageError: If workers lack dedicated proxies or the marks file cannot be opened.
    """
    path = config.getoption(OPTION)
    if path:
        from pytest import UsageError

        urls = config.getoption("--lesstests-urls")
        worker = getattr(config, "workerinput", {}).get("workerid")
        count = config.getoption("numprocesses", default=0)
        dist = config.getoption("dist", default="no")
        if not urls and (worker or count or dist != "no"):
            raise UsageError(f"{OPTION} needs a serial run. Disable pytest-xdist with -n 0 or use watch --workers.")
        if urls and dist == "each":
            raise UsageError("Disable xdist --dist=each. It repeats every test on every worker.")
        if urls and not worker and (not count or count != urls.count(",") or os.getenv("PYTEST_XDIST_WORKER")):
            raise UsageError("Use the xdist worker count and URLs printed by watch --workers.")
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            if urls and not worker:
                # Only the controller truncates the file. It also receives copies of worker events.
                config.pluginmanager.register(WorkerLog(Path(path)), "lesstests-worker-log")
                return
            writer = MarkWriter(path, worker)
        except OSError as error:
            raise UsageError(f"Cannot write {OPTION} file: {error}") from error
        config.pluginmanager.register(writer, "lesstests-mark-writer")
