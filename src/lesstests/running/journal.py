"""Keeps which test sent which request during one run, and resets the API between tests."""

import subprocess
import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from tempfile import TemporaryFile

from lesstests.traffic.http_exchange import Exchange
from lesstests.traffic.recording import Outcome, RecordedTest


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
                raise ValueError(f"The test name {name!r} is not one line of text. Rename the test.")
            if self._running:
                raise ValueError(f"{name} started while {self._running.name} still ran. Run the tests one at a time.")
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
                raise ValueError(f"The reset command failed with exit code {status}: {told}")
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
                raise ValueError(f"{name} ended but it was not running. Run the tests one at a time.")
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
