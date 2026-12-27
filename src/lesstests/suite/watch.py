"""Record the traffic of a whole suite run and join it with the times of its tests."""

import base64
import bisect
import hashlib
import json
import shlex
import shutil
import signal
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass, replace
from itertools import chain, zip_longest
from operator import attrgetter
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import Self, TextIO

from lesstests.api_traffic.request_response import Exchange, Headers, HttpRequest
from lesstests.previous import PreviousResults
from lesstests.privacy import message as safe_message
from lesstests.privacy import private_file
from lesstests.record.proxy import Address, ExchangeLog, LoopbackProxy, Proxy, RecordingProxy
from lesstests.record.upstream import HttpsUpstream
from lesstests.suite import plugin
from lesstests.suite.control import Control
from lesstests.suite.layout import SERVICE, Call, SuiteFile, SuiteRecording
from lesstests.suite.plugin.lesstests_marks import LogStatus, OpenedFiles, coding, valid_id

EXCHANGES = "exchanges.jsonl"
MARKS = "marks.jsonl"
LAYOUT = "suite.jsonl"


Pending = dict[threading.Thread, dict[str, object]]


def _empty(name: str) -> None:
    if not isinstance(name, str) or not SERVICE.fullmatch(name):
        raise ValueError("Invalid service name.")
    print(f"Warning: No requests recorded for service {name}. Check the test client URL.", file=sys.stderr)


class WallClock:
    """Notice when the system clock moves back, since the test runner reads the same clock."""

    def __init__(self) -> None:
        """Compare the system clock with one that never moves back."""
        self._checked = time.monotonic_ns()
        self._earliest, _ = self._offset()

    @staticmethod
    def _offset() -> tuple[int, int]:
        """Read both clocks. The thread can pause between two readings, so keep the closest pair.

        Returns:
            The smallest and largest possible difference in nanoseconds.
        """
        pairs: list[tuple[int, int]] = []
        for _ in range(3):
            before, wall, after = time.monotonic_ns(), time.time_ns(), time.monotonic_ns()
            pairs.append((wall - after, wall - before))
        return min(pairs, key=lambda pair: pair[1] - pair[0])

    def moved_back(self) -> bool:
        """Check the time since the last call. Some systems correct a clock slowly, by up to 0.05%.

        Returns:
            Whether the clock went back in one step.
        """
        checked = time.monotonic_ns()
        slow = (checked - self._checked) // 2000
        earliest, latest = self._offset()
        back = latest + slow < self._earliest
        self._checked, self._earliest = checked, earliest
        return back


class ArrivalLog(ExchangeLog):
    """Writes every exchange to a file when its answer is back, with the time on this machine's clock.

    Headers are omitted. The target and bodies can hold secrets. A request that got no full
    answer from the API is written with its error, so it is never lost without a trace.
    """

    def __init__(
        self, file: TextIO, lock: threading.Lock, pending: Pending, status: LogStatus, control: Control | None = None
    ) -> None:
        """Share one file and lock across all proxy ports."""
        super().__init__()
        self._control = control
        self._clock = None if control else WallClock()
        self._pending = pending
        self._status = status
        self._file = file
        self._write = lock
        self._source: dict[str, object] = {}
        self.service = ""
        self.received = False

    def listen(self, stack: ExitStack, proxy: Proxy, worker: str | None) -> None:
        """Open a port and identify its worker before the first write."""
        with self._write:
            proxy.log = self
            stack.enter_context(proxy)
            if self.service:
                self._source = {"service": self.service}
            if worker is not None:
                self._source = {"worker": worker, "port": proxy.port}

    def request_time(self) -> int:
        """Use the same clock for incoming requests and control calls.

        Returns:
            The request time in nanoseconds.
        """
        with self._write:
            self.received = True
            started = self._control.now() if self._control else super().request_time()
            self._pending[threading.current_thread()] = {"ns": started, **self._source}
            return started

    def sent(self, request: HttpRequest) -> None:
        """Keep the request while waiting for an answer."""
        with self._write:
            if pending := self._pending.get(threading.current_thread()):
                pending["request"] = request

    @staticmethod
    def _coding(headers: Headers) -> str:
        """Classify all content encoding headers in order.

        Returns:
            A safe label for the body.
        """
        return coding(",".join(v for k, v in headers.pairs if k.lower() == "content-encoding"))

    @staticmethod
    def _websocket(request: HttpRequest) -> dict[str, bool]:
        """Mark a WebSocket request, since a refused one looks like any other.

        Returns:
            The extra field of the row, if any.
        """
        return {"websocket": True} if (request.headers.get("Upgrade") or "").strip().lower() == "websocket" else {}

    @staticmethod
    def _prepare_error(row: dict[str, object]) -> None:
        """Replace the pending request with just its method, target and encoded body."""
        if isinstance(request := row.pop("request", None), HttpRequest):
            if label := ArrivalLog._coding(request.headers):
                row["codings"] = [label, ""]
            row.update(
                method=request.method,
                target=request.target,
                request_body=base64.b64encode(request.body.data).decode(),
                **ArrivalLog._websocket(request),
            )

    def add(self, exchange: Exchange) -> None:
        """Write one line for the exchange."""
        row = {
            "ns": exchange.sent_ns if self._control else time.time_ns(),
            "method": exchange.request.method,
            "target": exchange.request.target,
            "status": exchange.response.status,
            "request_body": base64.b64encode(exchange.request.body.data).decode("ascii"),
            "answer_body": base64.b64encode(exchange.response.body.data).decode("ascii"),
            **self._websocket(exchange.request),
        }
        labels = [self._coding(exchange.request.headers), self._coding(exchange.response.headers)]
        if any(labels):
            row["codings"] = labels
        if exchange.sent_ns is not None:
            row["sent_ns"] = exchange.sent_ns
        self._line(row)

    def fail(self, message: str, sent_ns: int | None = None, *, answered: bool = False) -> None:
        """Keep delivery errors separate from requests the API never answered."""
        row: dict[str, object] = {"ns": time.time_ns(), "error": safe_message(message)}
        if sent_ns is not None:
            row["sent_ns"] = sent_ns
        if answered:
            row["answered"] = True
        self._line(row)

    def _check_clock(self) -> None:
        if self._clock and self._clock.moved_back():
            error = "The system clock moved back during the run, so requests can belong to another test. Record again."
            self._file.write(self._status.record(json.dumps({"unsupported": error}) + "\n"))

    def _line(self, row: dict[str, object]) -> None:
        with self._write:
            # A request still in flight when the watch stops comes back after the file is closed.
            if not self._file.closed:
                pending = self._pending.pop(threading.current_thread(), None)
                if pending and "error" in row:
                    self._prepare_error(pending)
                    row = pending | row
                self._check_clock()
                self._file.write(self._status.record(json.dumps(row | self._source) + "\n"))

    def finish_service(self) -> None:
        """Keep empty services in the log so join can repeat the warning."""
        if self.service and not self.received:
            self._line({"empty_service": True})
            _empty(self.service)

    def close(self) -> None:
        """Count requests still waiting for an answer when the recording stops."""
        with self._write:
            self._check_clock()
            for row in self._pending.values():
                self._prepare_error(row)
                line = json.dumps({**row, "error": "Recording stopped before the answer"}) + "\n"
                self._file.write(self._status.record(line))
            self._pending.clear()
            self._file.close()
            self._status.finish()


class Watch:
    """A reverse proxy in front of the API that writes `exchanges.jsonl` into a run folder until it is stopped."""

    def __init__(
        self,
        listen: Address,
        upstream: Address | HttpsUpstream | None,
        folder: Path,
        workers: int = 0,
        url_env: str = "API_URL",
        *,
        control: int | None = None,
        service: str = "",
    ) -> None:
        """Use a fixed upstream or, with None, a proxy restricted to loopback addresses."""
        self._control = Control(folder / MARKS, control) if control is not None else None
        self.folder = folder
        self._host = listen.host
        self._url_env = url_env
        folder.mkdir(parents=True, exist_ok=True)
        self._status = LogStatus(folder / EXCHANGES)
        self._status.start()

        # The joined file describes the exchanges this run is about to replace.
        PreviousResults(folder).keep(folder / LAYOUT)
        self._file = private_file(folder / EXCHANGES, buffering=1)
        self._lock = threading.Lock()
        self._pending: Pending = {}
        self._services: list[tuple[Address, Proxy, ArrivalLog]] = []
        self.add_service(service, listen, upstream)
        _, self._proxy, self._log = self._services[0]
        self._workers = [self._make_proxy(Address(listen.host, 0), upstream) for _ in range(workers)]
        self._stack = ExitStack()

    @staticmethod
    def _make_proxy(listen: Address, upstream: Address | HttpsUpstream | None) -> Proxy:
        # The test decides how long it waits, so a long poll must not end in an error of the proxy.
        return LoopbackProxy(listen) if upstream is None else RecordingProxy(listen, upstream, None)

    def add_service(self, name: str, listen: Address, upstream: Address | HttpsUpstream | None) -> None:
        """Give each proxy its own label and share the log file, clock and lock."""
        proxy = self._make_proxy(listen, upstream)
        log = ArrivalLog(self._file, self._lock, self._pending, self._status, self._control)
        log.service = name
        proxy.log = log
        self._services.append((listen, proxy, log))

    @property
    def service_urls(self) -> dict[str, str]:
        """The URL for each test client."""
        return {
            log.service: f"http://{('[' + addr.host + ']') if ':' in addr.host else addr.host}:{proxy.port}"
            for addr, proxy, log in self._services
        }

    def __enter__(self) -> Self:
        """Open the port.

        Returns:
            The running watch.
        """
        with ExitStack() as stack:
            stack.callback(self._log.close)
            if self._control:
                self._control.start()
                stack.callback(self._control.stop)
            for _, proxy, log in self._services:
                stack.callback(log.finish_service)
                log.listen(stack, proxy, "main" if self._workers else None)
            for index, proxy in enumerate(self._workers):
                ArrivalLog(self._file, self._lock, self._pending, self._status).listen(stack, proxy, f"gw{index}")
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *error: object) -> None:
        """Close the port and the file."""
        self._stack.close()

    @property
    def control_port(self) -> int | None:
        """The local control port when requested."""
        return self._control.port if self._control else None

    @property
    def port(self) -> int:
        """The port the proxy listens on."""
        return self._proxy.port

    @property
    def urls(self) -> list[str]:
        """The main process URL followed by each worker URL."""
        host = f"[{self._host}]" if ":" in self._host else self._host
        return [f"http://{host}:{proxy.port}" for proxy in [self._proxy, *self._workers]]

    @property
    def _pytest_options(self) -> list[str]:
        marks = (self.folder / MARKS).resolve()
        # A separate path to an existing file can change pytest's root. The controller creates it before workers start.
        if not self._workers and not marks.exists():
            return ["--lesstests-marks", str(marks)]
        options = [f"--lesstests-marks={marks}"]
        if not self._workers:
            return options
        options.extend(["-p", "xdist", "-n", str(len(self._workers)), "--max-worker-restart=0"])
        options.extend(["--lesstests-urls", ",".join(self.urls), "--lesstests-url-env", self._url_env])
        return options

    @property
    def pytest_arguments(self) -> str:
        """Load the standalone file from the plugin folder on PYTHONPATH.

        Returns:
            Shell arguments for pytest in a separate environment.
        """
        return shlex.join(["-p", "lesstests_marks", *self._pytest_options])

    @staticmethod
    def plugin_arguments(folder: Path) -> str:
        """Name the marks file for a standalone pytest plugin.

        Returns:
            The arguments for the given run folder.
        """
        return f"-p lesstests_marks --lesstests-marks {shlex.quote(str((folder / MARKS).resolve()))}"

    @property
    def installed_pytest(self) -> str:
        """Load the plugin from the installed package.

        Returns:
            A shell command for the suite's environment.
        """
        return shlex.join(["python", "-m", "pytest", "-p", "lesstests.suite.plugin", *self._pytest_options])

    @staticmethod
    def plugin_folder() -> Path:
        """The folder a suite puts on `PYTHONPATH` to load the marks plugin.

        Returns:
            The folder.
        """
        return Path(plugin.__path__[0])

    def serve(self, ready: Callable[[], None] | None = None) -> None:
        """Run until the process gets an interrupt or a terminate signal."""
        signals = {signal.SIGINT, signal.SIGTERM}

        # Blocked signals wait in a queue for `sigwait`, so no handler can run at a bad moment.
        signal.pthread_sigmask(signal.SIG_BLOCK, signals)
        try:
            with self:
                if ready:
                    ready()
                signal.sigwait(signals)
        finally:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, signals)


@dataclass(frozen=True, slots=True)
class Mark:
    """When one test ran and how it ended."""

    test: str
    start_ns: int
    end_ns: int
    outcome: str
    worker: str | None = None
    source: str | None = None
    row: str | None = None
    websockets: tuple[str, ...] = ()
    websockets_before: tuple[str, ...] = ()
    retried: bool = False
    rows: tuple[tuple[str, int], ...] | None = None
    attempt: int = 0
    jvm: str = ""

    def parts(self) -> Iterator["Mark"]:
        """Split a method at the ends of its rows, so that a repeated row replaces only itself.

        Yields:
            One mark per row and one for the rest of the method.
        """
        if not self.rows:
            yield self
            return
        start = self.start_ns
        for row, end in self.rows:
            # A failed row that nothing repeats fails the whole method, which the last mark of the test tells.
            yield replace(self, start_ns=start, end_ns=end, outcome="passed", row=row, rows=())
            start = end
        yield replace(self, start_ns=start, rows=())


class SuiteJoin:
    """Match requests by worker and request time, falling back to answer time for older recordings.

    Both files carry times of one clock, so the proxy and the tests must run on one machine.
    Each worker must run its own tests one after another.
    """

    def __init__(self, marks: list[Mark]) -> None:
        """Keep the marks in the order the tests started.

        Raises:
            ValueError: If ids or times are invalid, tests overlap on a worker or one id occurs on different workers.
        """
        self.marks = sorted(marks, key=lambda mark: mark.start_ns)
        self.nameless: list[tuple[int, int, str]] = []
        self.opened: dict[str, str] = {}
        self.unnamed: set[str] = set()
        self._windows: dict[str | None, list[Mark]] = {}
        workers: dict[str, str | None] = {}
        for mark in self.marks:
            if not valid_id(mark.test):
                raise ValueError("Each test id must be nonempty and fit on one line.")
            if workers.setdefault(mark.test, mark.worker) != mark.worker:
                raise ValueError(f"Test {mark.test!r} ran on different workers. Use a unique id for each test.")
            parts = list(mark.parts())
            if any(part.end_ns < part.start_ns for part in parts):
                raise ValueError(f"{mark.test} ended before it started. Check the clock used for the marks.")
            windows = self._windows.setdefault(mark.worker, [])
            if windows and mark.start_ns < windows[-1].end_ns:
                raise ValueError(f"Tests {windows[-1].test!r} and {mark.test!r} overlap. Run each worker serially.")
            windows.extend(parts)
        self.unowned = self.unanswered = self.incomplete = 0
        self._starts = {worker: [mark.start_ns for mark in windows] for worker, windows in self._windows.items()}
        self.with_requests: set[str] = set()
        self._incomplete_requests: Counter[str] = Counter()
        self._mixed_rows: Counter[str] = Counter()
        self._websockets: dict[int | None, Counter[str]] = {}
        self._last: dict[tuple[str, str | None], Mark] = {}
        old: Counter[str] = Counter()
        for mark in chain.from_iterable(self._windows.values()):
            if mark.row is None and "#" in mark.test and not any(part in mark.test for part in ("/", "::", "@")):
                old[mark.test] += 1
            elif mark.row not in ("data", "retry"):
                self._last[mark.test, mark.row] = mark
        # A later attempt repeats the whole test, also with other data rows.
        self._attempts: dict[tuple[str, str], int] = {}
        for mark in self.marks:
            key = mark.test, mark.jvm
            self._attempts[key] = max(mark.attempt, self._attempts.get(key, 0))
        self.ambiguous = sum(count > 1 for count in old.values())
        self.retried = 0

    @classmethod
    def read(cls, path: Path) -> Self:
        """Read a marks file.

        Returns:
            The join.

        Raises:
            ValueError: If the control run is incomplete or invalid.
        """
        marks = []
        nameless = []
        opened = {}
        for row in LogStatus.rows(path):
            if "error" in row:
                raise ValueError(row["error"])
            if "control_error" in row:
                raise ValueError(row["control_error"])
            if "nameless" in row:
                nameless.append((int(row["start_ns"]), int(row["end_ns"]), row["nameless"]))
                continue
            OpenedFiles.merge(opened, row.get("opened", {}))
            marks.append(
                Mark(
                    row["test"],
                    int(row["start_ns"]),
                    int(row["end_ns"]),
                    row["outcome"],
                    row.get("worker"),
                    row.get("source"),
                    row.get("row"),
                    tuple(row.get("websockets", ())),
                    tuple(row.get("websockets_before", ())),
                    row.get("retried") is True,
                    tuple((key, int(end)) for key, end in row["rows"]) if "rows" in row else None,
                    int(row.get("attempt", 0)),
                    row.get("jvm", ""),
                )
            )
        join = cls(marks)
        join.nameless = nameless
        join.opened = opened
        return join

    @classmethod
    def seconds(cls, path: Path) -> float | None:
        """Add up how long each worker of the recording ran its tests.

        Returns:
            The seconds, or None without a complete marks file.
        """
        try:
            windows = cls.read(path)._windows.values()
        except (OSError, ValueError, KeyError):
            return None
        return sum(marks[-1].end_ns - marks[0].start_ns for marks in windows) / 1e9

    def _window(self, ns: int, worker: str | None) -> Mark | None:
        """Find the test running on this worker at a time.

        Returns:
            The mark, including an earlier attempt, or None outside all windows.
        """
        windows = self._windows.get(worker)
        if not windows:
            return None
        number = bisect.bisect_right(self._starts[worker], ns) - 1
        if number < 0 or ns > windows[number].end_ns:
            return None
        return windows[number]

    def _final(self, mark: Mark) -> bool:
        last = mark.attempt == self._attempts[mark.test, mark.jvm]
        return last and mark.row != "retry" and self._last.get((mark.test, mark.row), mark) is mark

    @property
    def again(self) -> list[str]:
        """The tests with more than one attempt, in run order."""
        parts = sorted(chain.from_iterable(self._windows.values()), key=attrgetter("start_ns"))
        return list(dict.fromkeys(part.test for part in parts if part.retried or not self._final(part)))

    def _mixed(self, mark: Mark) -> bool:
        """Tell whether an earlier attempt of a JUnit method does not say which row sent a request.

        Returns:
            True for a recording by an older listener and for rows that ran at the same time.
        """
        return mark.rows is None and mark.row not in (None, "data", "retry")

    def recording(self, exchanges: Path) -> SuiteRecording:
        """Build the layout from the exchanges a watch wrote.

        Returns:
            The recording. A test that ran more than once keeps its last outcome. Requests that got no
            answer count towards `unanswered` and keep their sent fields when available.
        """
        return self._recording(list(self._calls(exchanges)))

    def _recording(self, calls: list[Call]) -> SuiteRecording:
        outcomes = {mark.test: mark.outcome for mark in self.marks}
        incomplete = {test: n for test, n in self._incomplete_requests.items() if outcomes[test] == "passed"}
        return SuiteRecording(
            list(outcomes),
            outcomes,
            calls,
            self.unowned,
            self.unanswered,
            incomplete_requests=incomplete,
            unseen_websockets=self._unseen(),
            mixed_rows={test: n for test, n in self._mixed_rows.items() if outcomes[test] == "passed"},
            retried=self.again,
        )

    def _missed(self, opened: Iterable[str], start_ns: int | None) -> int:
        """Count the WebSockets that the proxy did not see in one window, or outside all of them.

        Returns:
            The number without a recorded request to the same address.
        """
        return (Counter(opened) - self._websockets.get(start_ns, Counter())).total()

    def _unseen(self) -> dict[str, int]:
        """Find the passing tests whose WebSocket went around the proxy.

        Returns:
            The number of such WebSockets per test.
        """
        found: Counter[str] = Counter()
        for mark in self.marks:
            # Only pytest notes WebSockets and only JUnit notes rows. A mark with both would need a count per row.
            if mark.websockets and mark.outcome == "passed" and self._final(mark):
                found[mark.test] += self._missed(mark.websockets, mark.start_ns)
        return dict(+found)

    def notices(self, recording: SuiteRecording) -> Iterator[str]:
        """Say which retried tests mix up their rows and which WebSockets went around the proxy.

        Yields:
            One line for each kind of test and one for the WebSockets outside them, if any.
        """
        if mixed := recording.mixed_rows:
            tests = "1 retried test does" if len(mixed) == 1 else f"{len(mixed)} retried tests do"
            yield (
                f"{tests} not tell which data row sent a request, such as {safe_message(next(iter(mixed)))!r}. "
                f"Every pick keeps {'it' if len(mixed) == 1 else 'them'}. See docs/jvm.md#retries."
            )
        if found := recording.unseen_websockets:
            tests = "1 passing test" if len(found) == 1 else f"{len(found)} passing tests"
            yield (
                f"{tests} opened a WebSocket that went around the proxy, such as {safe_message(next(iter(found)))!r}. "
                f"Every pick keeps {'it' if len(found) == 1 else 'them'}. See docs/fixed-address.md."
            )
        if count := self._missed((target for mark in self.marks for target in mark.websockets_before), None):
            subject = "1 WebSocket" if count == 1 else f"{count} WebSockets"
            yield f"{subject} opened outside every test went around the proxy."

    def _calls(self, exchanges: Path) -> Iterator[Call]:
        self._incomplete_requests.clear()
        self._mixed_rows.clear()
        self._websockets.clear()
        self.unowned = self.unanswered = self.incomplete = self.retried = 0
        self.unnamed.clear()
        for row in LogStatus.rows(exchanges):
            if row.get("empty_service"):
                _empty(row["service"])
                continue
            if "unsupported" in row:
                raise ValueError(row["unsupported"])
            sent = int(row.get("sent_ns", row["ns"]))
            mark = self._window(sent, row.get("worker"))
            if "target" in row and (row.get("websocket") or row.get("status") == 101):
                seen = self._websockets.setdefault(mark and mark.start_ns, Counter())
                seen[hashlib.sha256(row["target"].encode()).hexdigest()] += 1
            if mark is None:
                self.unnamed.update(engine for start, end, engine in self.nameless if start <= sent <= end)
            if "error" in row and row.get("answered"):
                continue
            if mark and self._mixed(mark) and not self._final(mark):
                self._mixed_rows[mark.test] += 1
            if "error" in row:
                self.unanswered += 1
                if row.get("status") or not row.get("method") or not row.get("target"):
                    if mark and self._final(mark) and mark.outcome == "passed":
                        self._incomplete_requests[mark.test] += 1
                    continue
                row["status"] = None
            if mark is None or not self._final(mark):
                if "error" in row:
                    continue
                self.unowned += 1
                self.retried += mark is not None
            else:
                self.incomplete += row.get("incomplete") is True
                row["test"] = mark.test
                yield Call.from_dict(row)

    def made(self, folder: Path) -> bool:
        """Compare `suite.jsonl` with the marks and exchanges next to it, without keeping bodies in memory.

        Unanswered requests do not count, since older versions left them out.

        Returns:
            Whether both hold the same tests, outcomes and answered requests.
        """
        fields = attrgetter("test", "service", "method", "target", "status", "request_body", "answer_body")
        with (folder / LAYOUT).open(encoding="utf-8") as file:
            suite = SuiteFile(file)
            outcomes = {mark.test: mark.outcome for mark in self.marks}
            if (suite.head.tests, suite.head.outcomes) != (list(outcomes), outcomes):
                return False
            both = (suite, self._calls(folder / EXCHANGES))
            old, new = ((fields(call) for call in calls if call.status is not None) for calls in both)
            same = all(before == after for before, after in zip_longest(old, new))
            now, kept = self._recording([]), attrgetter("unseen_websockets", "mixed_rows")
            return same and kept(suite.head) == kept(now)

    def write(self, folder: Path) -> tuple[SuiteRecording, int]:
        """Write the joined file without keeping the calls in memory.

        Returns:
            The head of the recording and the number of owned requests.
        """
        count = 0
        self.with_requests.clear()
        # The head needs the final unowned count, so spool the calls until all exchanges have been read.
        with TemporaryFile(mode="w+", encoding="utf-8", dir=folder) as calls:
            for call in self._calls(folder / EXCHANGES):
                self.with_requests.add(call.test)
                calls.write(json.dumps(call.to_dict()) + "\n")
                count += 1
            recording = self._recording([])
            self.with_requests.update(recording.incomplete_requests, recording.unseen_websockets, recording.mixed_rows)
            calls.seek(0)
            with TemporaryDirectory(dir=folder) as temporary:
                layout = Path(temporary) / LAYOUT
                with private_file(layout) as file:
                    recording.write_head(file, count)
                    shutil.copyfileobj(calls, file)
                layout.replace(folder / LAYOUT)
        return recording, count

    def run_folder(self, folder: Path) -> SuiteRecording:
        """Join the exchanges of a run folder and write `suite.jsonl` next to them.

        Returns:
            The recording that was written.
        """
        recording = self.recording(folder / EXCHANGES)
        recording.save(folder / LAYOUT)
        return recording
