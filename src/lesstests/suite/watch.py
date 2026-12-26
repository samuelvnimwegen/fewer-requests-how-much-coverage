"""Record the traffic of a whole suite run and join it with the times of its tests."""

import base64
import bisect
import json
import shlex
import shutil
import signal
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryFile
from typing import Self

from lesstests.http.exchange import Exchange
from lesstests.record.proxy import Address, ExchangeLog, RecordingProxy
from lesstests.suite import plugin
from lesstests.suite.layout import Call, SuiteRecording

EXCHANGES = "exchanges.jsonl"
MARKS = "marks.jsonl"
LAYOUT = "suite.jsonl"


class ArrivalLog(ExchangeLog):
    """Writes every exchange to a file when its answer is back, with the time on this machine's clock.

    No header is written, so no token or authorization value reaches the file. A request that got no full
    answer from the API is written with its error, so it is never lost without a trace.
    """

    def __init__(self, path: Path) -> None:
        """Start a new file."""
        super().__init__()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("w", buffering=1, encoding="utf-8")
        self._write = threading.Lock()

    def add(self, exchange: Exchange) -> None:
        """Write one line for the exchange."""
        row = {
            "ns": time.time_ns(),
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
                self._file.write(json.dumps(row) + "\n")

    def close(self) -> None:
        """Close the file."""
        with self._write:
            self._file.close()


class Watch:
    """A reverse proxy in front of the API that writes `exchanges.jsonl` into a run folder until it is stopped."""

    def __init__(self, listen: Address, upstream: Address, folder: Path) -> None:
        """Set up the proxy without opening the port yet."""
        self.folder = folder
        self._log = ArrivalLog(folder / EXCHANGES)
        self._proxy = RecordingProxy(listen, upstream)
        self._proxy.log = self._log

    def __enter__(self) -> Self:
        """Open the port.

        Returns:
            The running watch.
        """
        self._proxy.start()
        return self

    def __exit__(self, *error: object) -> None:
        """Close the port and the file."""
        self._proxy.stop()
        self._log.close()

    @property
    def port(self) -> int:
        """The port the proxy listens on."""
        return self._proxy.port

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
        """Keep the marks in the order the tests started.

        Raises:
            ValueError: If two tests ran at the same time.
        """
        self.marks = sorted(marks, key=lambda mark: mark.start_ns)
        for first, second in pairwise(self.marks):
            if second.start_ns < first.end_ns:
                raise ValueError(f"Tests {first.test!r} and {second.test!r} overlap. Run the suite serially.")
        self.unowned = self.unanswered = 0
        self._starts = [mark.start_ns for mark in self.marks]
        self._last = {mark.test: mark for mark in self.marks}
        self.retried = 0

    @classmethod
    def read(cls, path: Path) -> Self:
        """Read a marks file.

        Returns:
            The join.
        """
        with path.open(encoding="utf-8") as file:
            rows = (json.loads(line) for line in file if line.strip())
            return cls([Mark(row["test"], int(row["start_ns"]), int(row["end_ns"]), row["outcome"]) for row in rows])

    def _window(self, ns: int) -> Mark | None:
        """Find the window, including earlier attempts.

        Returns:
            The mark covering the request time, or None outside all windows.
        """
        number = bisect.bisect_right(self._starts, ns) - 1
        if number < 0 or ns > self.marks[number].end_ns:
            return None
        return self.marks[number]

    def owner(self, ns: int) -> str | None:
        """Find the test that was running at a time.

        Returns:
            The test, or None between two tests and outside the run.
        """
        mark = self._window(ns)
        return mark.test if mark and self._last[mark.test] is mark else None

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
        self.unowned = self.unanswered = self.retried = 0
        with exchanges.open(encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                row = json.loads(line)
                test = self.owner(int(row["ns"]))
                if "error" in row:
                    self.unanswered += 1
                elif test is None:
                    self.unowned += 1
                    if self._window(int(row["ns"])) is not None:
                        self.retried += 1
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
