"""A pytest plugin that writes when every test started and ended, and how it ended.

Use `-p lesstests.suite.plugin` after installing the wheel. Without lesstests, add this folder to
`PYTHONPATH` and use `-p lesstests_marks`. Use `--lesstests-marks marks.jsonl` for the proxy
or `--lesstests-in-process suite.jsonl` for calls that stay in Python.
"""

import contextlib
import hashlib
import json
import os
import stat
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, TextIO

OPTION = "--lesstests-marks"
DIRECT = "--lesstests-in-process"
CLIENTS = ".lesstests_inprocess" if __package__ else "lesstests_inprocess"


def valid_id(test: object) -> bool:
    """Check that the test can occupy one line in a saved list.

    Returns:
        True for a nonblank string without a line break.
    """
    return isinstance(test, str) and bool(test.strip()) and test.splitlines() == [test]


def coding(value: str | None) -> str:
    """Classify a content coding without copying arbitrary header values.

    Returns:
        A fixed label or an empty string for identity.
    """
    label = value.strip().lower() if isinstance(value, str) else ""
    if not label or label == "identity":
        return ""
    if "," in label:
        return "stacked"
    return label if label in {"br", "gzip", "deflate", "zstd"} else "other"


def private_file(path: Path, *, append: bool = False) -> TextIO:
    """Open a private log even when only the standalone plugin is installed.

    Returns:
        A line buffered stream for this process.
    """
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC)
    stream = os.fdopen(os.open(path, flags, 0o600), "a" if append else "w", buffering=1, encoding="utf-8")
    if hasattr(os, "fchmod") and stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        with contextlib.suppress(PermissionError):
            os.fchmod(stream.fileno(), 0o600)
    return stream


class PlainIds:
    """Keeps the group that xdist before 3.9 adds to an id on its worker out of the recording."""

    def __init__(self) -> None:
        """Start without groups."""
        self.found: dict[str, str] = {}

    @staticmethod
    def of(item: Any) -> str:
        """Leave out the group, since pytest cannot select an id with it.

        Returns:
            The id of the test in a run without workers.
        """
        if "@" not in item.nodeid or not item.config.getoption("loadgroup", False):
            return item.nodeid
        plain = f"{item.parent.nodeid}::{item.name}"
        return plain if item.nodeid.startswith(f"{plain}@") else item.nodeid

    def learn(self, items: list[Any]) -> None:
        """Note the ids with a group. An item hashes by its id, so a project loses an item that is renamed."""
        self.found = {item.nodeid: plain for item in items if (plain := self.of(item)) != item.nodeid}

    def name(self, nodeid: str) -> str:
        """Look up an id that pytest reports.

        Returns:
            The id without the group.
        """
        return self.found.get(nodeid, nodeid)


@dataclass
class TestWindow:
    """Track one attempt from fixture setup through cleanup."""

    test: str
    start_ns: int = field(default_factory=time.time_ns)
    outcome: "str | None" = None
    websockets: list[str] = field(default_factory=list)

    def report(self, report: Any) -> None:
        """Only a successful call can establish a pass. Worse outcomes take precedence."""
        if report.outcome == "rerun":
            self.outcome = None
        elif report.failed:
            self.outcome = "failed"
        elif report.skipped and self.outcome != "failed":
            self.outcome = "skipped"
        elif self.outcome is None and report.when == "call" and report.passed:
            self.outcome = "passed"


class LogStatus:
    """Track complete writes without changing the raw log format."""

    def __init__(self, path: Path) -> None:
        """Track the rows of one log."""
        self.path = path.with_name(path.name + ".status")
        self.count = 0
        self.digest = hashlib.sha256()

    def start(self) -> None:
        """Invalidate an earlier finish before opening the log."""
        with private_file(self.path) as file:
            file.write("started\n")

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
        with private_file(self.path, append=True) as file:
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
        private_file(path).close()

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

    def pytest_sessionfinish(self, exitstatus: int, session: Any) -> None:
        """Check that all reported tests left a mark before publishing a finish."""
        if self.lost or self.retrying or exitstatus not in (0, 1, 5) or self.completed < session.testscollected:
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
        self._status = LogStatus(Path(path)) if worker is None else None
        if self._status:
            self._status.start()
        self._complete = False
        self._worker = worker
        self._file = private_file(Path(path), append=bool(worker))
        self._running: dict[str, TestWindow] = {}
        self._remaining: set[str] = set()
        self._before: list[str] = []
        self._ids = PlainIds()

        # Pytest-rerunfailures starts and ends every attempt, and only the last one gets a row.
        self._retried: set[str] = set()

    def websocket(self, target: str) -> None:
        """Note a WebSocket that the suite opens. A hash keeps secrets in the address out of the marks."""
        noted = next((mark.websockets for mark in self._running.values()), self._before)
        noted.append(hashlib.sha256(target.encode()).hexdigest())

    def pytest_collection_finish(self, session: Any) -> None:
        """Note the ids before the first test runs."""
        self._ids.learn(session.items)
        self._remaining = {self._ids.name(item.nodeid) for item in session.items}

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """Note the start, before the first fixture of the test is set up."""
        test = self._ids.name(nodeid)
        self._running[test] = TestWindow(test)

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Keep the worst outcome of setup, call and teardown."""
        test = self._ids.name(report.nodeid)
        if mark := self._running.get(test):
            mark.report(report)
            if report.outcome == "rerun":
                self._retried.add(test)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Write the mark, after the last fixture of the test is torn down."""
        test = self._ids.name(nodeid)
        self._remaining.discard(test)
        mark = self._running.pop(test, None)
        if mark is not None and mark.outcome is not None:
            row: dict[str, Any] = {
                "test": test,
                "start_ns": mark.start_ns,
                "outcome": mark.outcome,
                "end_ns": time.time_ns(),
            }
            if test in self._retried:
                row["retried"] = True
            if mark.websockets:
                row["websockets"] = mark.websockets
            if self._before:
                row["websockets_before"], self._before = self._before, []
            if self._status:
                self._file.write(self._status.record(json.dumps(row) + "\n"))
                return
            import fcntl

            row["worker"] = self._worker
            fcntl.flock(self._file, fcntl.LOCK_EX)
            try:
                self._file.write(json.dumps(row) + "\n")
            finally:
                fcntl.flock(self._file, fcntl.LOCK_UN)

    def pytest_sessionfinish(self, exitstatus: int) -> None:
        """Accept passing, failing and empty suites, but never an interrupted run."""
        self._complete = exitstatus in (0, 1, 5) and not self._running and not self._remaining

    def pytest_unconfigure(self) -> None:
        """Close the file."""
        self._file.close()
        if self._complete and self._status:
            self._status.finish()


def pytest_addoption(parser: Any) -> None:
    """Declare the recording options."""
    parser.addoption("--lesstests-openapi", action="store_true", help="save the observed app description")
    parser.addoption(DIRECT, help="record direct HTTP test client calls in this suite file")
    parser.addoption(OPTION, help="write the start, end and outcome of every test to this file")
    parser.addoption("--lesstests-urls", help="proxy URLs for the controller and each local xdist worker")
    parser.addoption("--lesstests-url-env", default="API_URL", help="variable the suite reads for its API URL")


def pytest_load_initial_conftests(early_config: Any) -> None:
    """Attach clients and set the API URL before pytest imports the first conftest.

    Raises:
        UsageError: If the worker has no dedicated proxy.
    """
    options = early_config.known_args_namespace
    if direct := options.lesstests_in_process:
        import_module(CLIENTS, __package__).observe(early_config, Path(direct))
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
    """Register the requested plugin.

    Raises:
        UsageError: For incompatible options, distributed workers or an inaccessible file.
    """
    path = config.getoption(OPTION)
    direct = config.getoption(DIRECT)
    from pytest import UsageError

    urls = config.getoption("--lesstests-urls")
    worker = getattr(config, "workerinput", {}).get("workerid")
    if (root := os.environ.get("LESSTESTS_PYTEST_ROOT")) and (path or direct) and not worker:
        # A test can start pytest itself. Only the first start is the suite.
        with contextlib.suppress(OSError), open(root, "x", encoding="utf-8") as file:
            file.write(str(config.rootpath))
    if path:
        count = config.getoption("numprocesses", default=0)
        dist = config.getoption("dist", default="no")
        if not urls and (worker or count or dist != "no"):
            raise UsageError(f"{OPTION} needs a serial run. Disable pytest-xdist with -n 0 or use watch --workers.")
        if urls and dist == "each":
            raise UsageError("Disable xdist --dist=each. It repeats every test on every worker.")
        if urls and not worker and (not count or count != urls.count(",") or os.getenv("PYTEST_XDIST_WORKER")):
            raise UsageError("Use the xdist worker count and URLs printed by watch --workers.")
        if direct and Path(direct).resolve() == LogStatus(Path(path)).path.resolve():
            raise UsageError(f"Choose different files for the {OPTION} status and {DIRECT}.")
    if direct:
        import_module(CLIENTS, __package__).install(config, direct)
    if path:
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
        import_module(CLIENTS, __package__).WebSocketOpens(config, writer.websocket)
