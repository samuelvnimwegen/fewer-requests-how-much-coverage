"""Runs a test command behind the proxy and notes which test sent which request."""

import os
import shlex
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import Any

from lesstests.http_exchange import Exchange
from lesstests.recording import NameList, Outcome, RecordedTest, SuiteRecording
from lesstests.recording_proxy import LocalServer, RecordingProxy, ResponseChange


class ResetPolicy(StrEnum):
    """When the API goes back to its start state."""

    EVERY_TEST = "every-test"
    AFTER_WRITES = "after-writes"
    ONCE = "once"


@dataclass(slots=True)
class RunSettings:
    """How to run a suite. The recording keeps this, so a later command can run the same suite again."""

    command: list[str]
    upstream: str
    port: int = 0
    reset: str = ""
    reset_when: ResetPolicy = ResetPolicy.EVERY_TEST

    def __post_init__(self) -> None:
        """Turn a saved policy back into its enum."""
        self.reset_when = ResetPolicy(self.reset_when)


@dataclass(slots=True)
class RunJournal:
    """Collects the tests of one run. Every request goes to the test that ran when it arrived."""

    settings: RunSettings
    tests: dict[str, RecordedTest] = field(default_factory=dict)
    outside: int = 0
    resets: int = 0
    broken: str = ""
    _running: RecordedTest | None = None
    _started: float = 0.0
    _wrote: bool = True
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # Apart from the other lock, because a reset command can send its own requests through the proxy.
    _traffic: threading.Lock = field(default_factory=threading.Lock)

    def start(self, name: str) -> None:
        """Reset the API when the policy asks for it, then open the test.

        Raises:
            ValueError: If another test still runs, the reset fails or the name does not fit in a list of names.
        """
        with self._lock:
            if not name.strip() or name.splitlines() != [name]:
                self.broken = f"The test name {name!r} is not one line of text. Rename the test."
                raise ValueError(self.broken)
            if self._running:
                self.broken = f"{name} started while {self._running.name} still ran. Run the tests one at a time."
                raise ValueError(self.broken)
            self._reset()

            # The same test can start again, for its next data row or as a retry.
            self._running = self.tests.setdefault(name, RecordedTest(name, Outcome.SKIPPED))
            self._started = time.monotonic()

    def _reset(self) -> None:
        policy, first = self.settings.reset_when, self.resets == 0
        needed = first or policy is ResetPolicy.EVERY_TEST or (policy is ResetPolicy.AFTER_WRITES and self._wrote)
        if not self.settings.reset or not needed:
            return

        # A pipe would stay open as long as a server that the command leaves in the background.
        with TemporaryFile() as output:
            if status := subprocess.run(self.settings.reset, shell=True, stdout=output, stderr=output).returncode:
                output.seek(0)
                told = output.read().decode(errors="replace").strip()[-500:]
                self.broken = f"The reset command failed with exit code {status}: {told}"
                raise ValueError(self.broken)
        self.resets += 1
        self._wrote = False

    def end(self, name: str, outcome: Outcome) -> None:
        """Close the test. A test that ran more than once keeps its worst outcome.

        Raises:
            ValueError: If this test was not running.
        """
        with self._lock:
            test = self._running
            if not test or test.name != name:
                self.broken = f"{name} ended but it was not running. Run the tests one at a time."
                raise ValueError(self.broken)
            test.seconds += time.monotonic() - self._started
            test.outcome = max(test.outcome, outcome, key=[Outcome.SKIPPED, Outcome.PASSED, Outcome.FAILED].index)
            self._running = None

    def owner(self) -> RecordedTest | None:
        """Find the test that runs now.

        Returns:
            The test, or None between tests.
        """
        return self._running

    def add(self, owner: RecordedTest | None, exchange: Exchange) -> None:
        """Give an exchange to its test."""
        with self._traffic:
            self._wrote |= exchange.request.method not in ("GET", "HEAD", "OPTIONS")
            if owner:
                owner.exchanges.append(exchange)
            else:
                self.outside += 1

    def fail(self, owner: RecordedTest | None, error: str) -> None:
        """Give an unanswered request to its test. The API may have handled it, so it counts as a write."""
        with self._traffic:
            self._wrote = True
            if owner:
                owner.errors.append(error)
            else:
                self.outside += 1


class TestBoundaryServer(LocalServer):
    """The small local API that a test runner calls when a test starts and ends.

    `POST /start` holds the test name in its body. `POST /passed`, `/failed` and `/skipped` end that test.
    """

    def __init__(self, journal: RunJournal) -> None:
        """Take a free port."""
        self.journal = journal
        super().__init__(("127.0.0.1", 0), _BoundaryHandler)


class _BoundaryHandler(BaseHTTPRequestHandler):
    """Answers 204, or 409 with the reason when a call does not fit the run."""

    server: TestBoundaryServer  # pyright: ignore[reportIncompatibleVariableOverride]

    def do_POST(self) -> None:
        """Open or close the test named in the body."""
        name = self.rfile.read(int(self.headers["Content-Length"])).decode()
        event, reason = self.path.strip("/"), b""
        try:
            if event == "start":
                self.server.journal.start(name)
            else:
                self.server.journal.end(name, Outcome(event))
        except ValueError as error:
            reason = str(error).encode()
        self.send_response(409 if reason else 204)
        self.send_header("Content-Length", str(len(reason)))

        # Java keeps the connection of an HTTP/1.0 answer for its next call, although this server closes it.
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(reason)

    def log_message(self, format: str, *args: object) -> None:
        """Print nothing between the lines of the test runner."""


@dataclass(slots=True)
class SuiteRunner:
    """Runs the whole suite or some of its tests, and gives back a recording."""

    HOOKS = Path(__file__).parent / "hooks"

    settings: RunSettings

    def run(self, only: Sequence[str] | None = None, change: ResponseChange | None = None) -> SuiteRecording:
        """Run the test command once.

        Args:
            only: The tests to run. The hook in the test runner leaves out every other test.
            change: Replaces answers on their way to the test.

        Returns:
            The recording of this run. A run without a usable recording raises a RuntimeError.
        """
        journal = RunJournal(self.settings)
        with (
            RecordingProxy(self.settings.port, self.settings.upstream, journal, change) as proxy,
            TestBoundaryServer(journal) as boundaries,
            TemporaryDirectory() as folder,
        ):
            environment = self._environment(proxy.url, boundaries.url)
            environment.pop("LESSTESTS_ONLY", None)
            if only is not None:
                chosen = Path(folder) / "only.txt"
                NameList.write(chosen, only)
                environment["LESSTESTS_ONLY"] = str(chosen)
            command = [part.replace("{proxy}", proxy.url) for part in self.settings.command]
            started = time.monotonic()
            status = subprocess.run(command, env=environment).returncode
            seconds = time.monotonic() - started
        self._check(journal, only, status)
        settings: dict[str, Any] = asdict(self.settings)
        return SuiteRecording(list(journal.tests.values()), settings, seconds, journal.resets, journal.outside)

    def _environment(self, proxy: str, boundaries: str) -> dict[str, str]:
        """Tell the tests where the proxy is, and load the pytest hook when the command is pytest.

        Returns:
            The environment of the test command.
        """
        paths = [str(self.HOOKS), os.environ.get("PYTHONPATH", "")]
        return os.environ | {
            "LESSTESTS_PROXY": proxy,
            "LESSTESTS_CONTROL": boundaries,
            "PYTHONPATH": os.pathsep.join(filter(None, paths)),
            "PYTEST_PLUGINS": ",".join(filter(None, ["lesstests_pytest", os.environ.get("PYTEST_PLUGINS", "")])),
        }

    def _check(self, journal: RunJournal, only: Sequence[str] | None, status: int) -> None:
        """Refuse a run that cannot be trusted.

        Raises:
            RuntimeError: If the run broke off, overlapped, or did not listen to lesstests.
        """
        command = shlex.join(self.settings.command)
        unfinished = journal.owner()
        if journal.broken:
            raise RuntimeError(journal.broken)
        if unfinished:
            raise RuntimeError(f"The run stopped during {unfinished.name} with exit code {status}.")
        if status < 0:
            raise RuntimeError(f"Signal {-status} stopped `{command}` before the end.")
        if not journal.tests:
            raise RuntimeError(
                f"No test reported to lesstests and `{command}` gave exit code {status}. "
                "Look for an error above. If it did run tests, load the hook of docs/runners.md."
            )
        if only is not None and (extra := journal.tests.keys() - set(only)):
            raise RuntimeError(f"The runner also ran {len(extra)} tests that were not asked for, such as {min(extra)}.")
