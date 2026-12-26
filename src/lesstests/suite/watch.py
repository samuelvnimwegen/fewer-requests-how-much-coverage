"""Record the traffic of a whole suite run and join it with the times of its tests."""

import base64
import bisect
import json
import shlex
import shutil
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from typing import Self, TextIO

from lesstests.http.exchange import Exchange
from lesstests.record.proxy import Address, ExchangeLog, RecordingProxy
from lesstests.record.upstream import HttpsUpstream
from lesstests.suite import plugin
from lesstests.suite.control import Control
from lesstests.suite.layout import SERVICE, Call, SuiteRecording

EXCHANGES = "exchanges.jsonl"
MARKS = "marks.jsonl"
LAYOUT = "suite.jsonl"


def _empty(name: str) -> None:
    if not isinstance(name, str) or not SERVICE.fullmatch(name):
        raise ValueError("Invalid service name.")
    print(f"Warning: No requests recorded for service {name}. Check the test client URL.", file=sys.stderr)


class ArrivalLog(ExchangeLog):
    """Writes every exchange to a file when its answer is back, with the time on this machine's clock.

    No header is written, so no token or authorization value reaches the file. A request that got no full
    answer from the API is written with its error, so it is never lost without a trace.
    """

    def __init__(self, file: TextIO, lock: threading.Lock, control: Control | None = None) -> None:
        """Share one file and lock across all proxy ports."""
        super().__init__()
        self._control = control
        self._file = file
        self._write = lock
        self.service = ""
        self.received = False

    def request_time(self) -> int:
        """Use the same clock for incoming requests and control calls.

        Returns:
            The request time in nanoseconds.
        """
        self.received = True
        return self._control.now() if self._control else super().request_time()

    def add(self, exchange: Exchange) -> None:
        """Write one line for the exchange."""
        self.add_stream(exchange, time.time_ns())

    def add_stream(self, exchange: Exchange, started_ns: int) -> None:
        """Use the time the client was still reading when a stream ends after its test."""
        row = {
            "ns": exchange.sent_ns if self._control else started_ns,
            "method": exchange.request.method,
            "target": exchange.request.target,
            "status": exchange.response.status,
            "request_body": base64.b64encode(exchange.request.body.data).decode("ascii"),
            "answer_body": base64.b64encode(exchange.response.body.data).decode("ascii"),
        }
        self._line(row)

    def fail(self, message: str) -> None:
        """Write one line for a request that got no full answer."""
        self._line({"ns": time.time_ns(), "error": message})

    def _line(self, row: dict[str, object]) -> None:
        with self._write:
            # A request still in flight when the watch stops comes back after the file is closed.
            if not self._file.closed:
                if self.service:
                    row["service"] = self.service
                    self.received = True
                self._file.write(json.dumps(row) + "\n")

    def finish_service(self) -> None:
        """Keep empty services in the log so join can repeat the warning."""
        if self.service and not self.received:
            self._line({"empty_service": True})
            _empty(self.service)

    def close(self) -> None:
        """Close the file."""
        with self._write:
            self._file.close()


class Watch:
    """A reverse proxy in front of the API that writes `exchanges.jsonl` into a run folder until it is stopped."""

    def __init__(
        self,
        listen: Address,
        upstream: Address | HttpsUpstream,
        folder: Path,
        control: int | None = None,
        *,
        service: str = "",
    ) -> None:
        """Set up the proxy without opening the port yet."""
        self.folder = folder
        self._control = Control(folder / MARKS, control) if control is not None else None
        folder.mkdir(parents=True, exist_ok=True)
        self._file = (folder / EXCHANGES).open("w", buffering=1, encoding="utf-8")
        self._lock = threading.Lock()
        self._log = ArrivalLog(self._file, self._lock, self._control)
        self._services: list[tuple[Address, RecordingProxy, ArrivalLog]] = []
        self.add_service(service, listen, upstream)

    def add_service(self, name: str, listen: Address, upstream: Address | HttpsUpstream) -> None:
        """Give each proxy its own label and share the log file, clock and lock."""
        proxy = RecordingProxy(listen, upstream)
        log = ArrivalLog(self._file, self._lock, self._control) if self._services else self._log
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
        try:
            for _, proxy, _ in self._services:
                proxy.start()
            if self._control:
                self._control.start()
        except BaseException:
            for _, proxy, _ in self._services:
                proxy.stop()
            self._log.close()
            raise
        return self

    def __exit__(self, *error: object) -> None:
        """Close the port and the file."""
        for _, proxy, log in self._services:
            proxy.stop()
            log.finish_service()
        self._log.close()
        if self._control:
            self._control.stop()

    @property
    def control_port(self) -> int | None:
        """The local control port when requested."""
        return self._control.port if self._control else None

    @property
    def port(self) -> int:
        """The port the proxy listens on."""
        return self._services[0][1].port

    @property
    def pytest_arguments(self) -> str:
        """Load the standalone file from the plugin folder on PYTHONPATH.

        Returns:
            Shell arguments for pytest in a separate environment.
        """
        return f"-p lesstests_marks --lesstests-marks {shlex.quote(str((self.folder / MARKS).resolve()))}"

    @property
    def installed_pytest(self) -> str:
        """Load the plugin from the installed package.

        Returns:
            A shell command for the suite's environment.
        """
        marks = str((self.folder / MARKS).resolve())
        return shlex.join(["python", "-m", "pytest", "-p", "lesstests.suite.plugin", "--lesstests-marks", marks])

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


class SuiteJoin:
    """Gives every recorded request the test that was running when its answer came back.

    Both files carry times of one clock, so the proxy and the tests must run on one machine. Tests must run one
    after another, or two could be running at the same moment.
    """

    def __init__(self, marks: list[Mark]) -> None:
        """Keep the marks in the order the tests started."""
        self.marks = sorted(marks, key=lambda mark: mark.start_ns)
        self.unowned = self.unanswered = 0
        self._starts = [mark.start_ns for mark in self.marks]

    @classmethod
    def read(cls, path: Path) -> Self:
        """Read a marks file.

        Returns:
            The join.

        Raises:
            ValueError: If the control run is incomplete or invalid.
        """
        marks = []
        with path.open(encoding="utf-8") as file:
            for row in (json.loads(line) for line in file if line.strip()):
                if "control_error" in row:
                    raise ValueError(row["control_error"])
                marks.append(Mark(row["test"], int(row["start_ns"]), int(row["end_ns"]), row["outcome"]))
        return cls(marks)

    def owner(self, ns: int) -> str | None:
        """Find the test that was running at a time.

        Returns:
            The test, or None between two tests and outside the run.
        """
        number = bisect.bisect_right(self._starts, ns) - 1
        if number < 0 or ns > self.marks[number].end_ns:
            return None
        return self.marks[number].test

    def recording(self, exchanges: Path) -> SuiteRecording:
        """Build the layout from the exchanges a watch wrote.

        Returns:
            The recording. A test that ran more than once keeps its last outcome. Requests that got no
            answer are left out and counted in `unanswered`.
        """
        return self._recording(list(self._calls(exchanges)))

    def _recording(self, calls: list[Call]) -> SuiteRecording:
        outcomes = {mark.test: mark.outcome for mark in self.marks}
        return SuiteRecording(list(outcomes), outcomes, calls, self.unowned)

    def _calls(self, exchanges: Path) -> Iterator[Call]:
        self.unowned = self.unanswered = 0
        with exchanges.open(encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("empty_service"):
                    _empty(row["service"])
                    continue
                test = self.owner(int(row["ns"]))
                if "error" in row:
                    self.unanswered += 1
                elif test is None:
                    self.unowned += 1
                else:
                    row["test"] = test
                    yield Call.from_dict(row)

    def write(self, folder: Path) -> tuple[SuiteRecording, int]:
        """Write the joined file without keeping the calls in memory.

        Returns:
            The head of the recording and the number of owned requests.
        """
        count = 0
        # The head needs the final unowned count, so spool the calls until all exchanges have been read.
        with TemporaryFile(mode="w+", encoding="utf-8", dir=folder) as calls:
            for call in self._calls(folder / EXCHANGES):
                calls.write(json.dumps(call.to_dict()) + "\n")
                count += 1
            recording = self._recording([])
            calls.seek(0)
            with (folder / LAYOUT).open("w", encoding="utf-8") as file:
                file.write(json.dumps(recording.head) + "\n")
                shutil.copyfileobj(calls, file)
        return recording, count

    def run_folder(self, folder: Path) -> SuiteRecording:
        """Join the exchanges of a run folder and write `suite.jsonl` next to them.

        Returns:
            The recording that was written.
        """
        recording = self.recording(folder / EXCHANGES)
        recording.save(folder / LAYOUT)
        return recording
