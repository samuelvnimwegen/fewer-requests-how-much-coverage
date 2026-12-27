"""Reset policies that look at what the proxy saw since the last reset, and the names the command line takes."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import ClassVar, Self
from urllib.parse import urlsplit

from lesstests.api_traffic.request_response import Exchange
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import EveryClass, EveryTest, ResetPolicy
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome


class AfterTraffic(ABC):
    """Reset before the first test, then only after traffic that may have changed the data.

    A True from `due` means the reset happens now, so the traffic seen until then stops counting.
    """

    NAME: ClassVar[str]
    SAFE_METHODS: ClassVar[frozenset[str]] = frozenset({"GET", "HEAD", "OPTIONS"})

    # A request without a full answer may still have reached the service.
    ERRORS_COUNT: ClassVar[bool] = True

    def __init__(self, writes: frozenset[str] = frozenset()) -> None:
        """Start with a service nothing has touched. `writes` names requests like `GET /reset` that count as unsafe."""
        self._changed = False
        self._writes = writes

    @abstractmethod
    def changes(self, exchange: Exchange) -> bool:
        """Decide whether one exchange may have changed the data.

        Returns:
            True when the next test needs a reset.
        """

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Reset before the first test and after any exchange that `changes` names.

        Returns:
            True for a reset.
        """
        due = previous is None or self._changed
        if due:
            self._changed = False
        return due

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Remember whether any of this traffic may have changed the data."""
        changed = any(self.changes(exchange) for exchange in exchanges) or (self.ERRORS_COUNT and bool(errors))
        self._changed = self._changed or changed

    def facts(self) -> dict[str, str]:
        """Store the policy.

        Returns:
            The facts.
        """
        facts = {"reset": self.NAME}
        if self._writes:
            facts["reset_writes"] = ", ".join(sorted(self._writes))
        return facts

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Every recorded test when some are still missing, since the traffic of the stopped run is lost.

        Returns:
            The tests to record again.
        """
        return set(recorded) if set(tests) - recorded else set()

    def again(self, record: RecordedTest) -> bool:
        """Never run a test twice.

        Returns:
            False.
        """
        return False

    def unsafe(self, exchange: Exchange) -> bool:
        """Check whether the method may change data by the HTTP rules, or the request is one of the named writes.

        Returns:
            True for any method but GET, HEAD and OPTIONS, and for a named write.
        """
        method = exchange.request.method.upper()
        return method not in self.SAFE_METHODS or f"{method} {urlsplit(exchange.request.target).path}" in self._writes


class AfterWrites(AfterTraffic):
    """Reset after an unsafe request that the service accepted with a status under 400."""

    NAME: ClassVar[str] = "after writes"

    def changes(self, exchange: Exchange) -> bool:
        """An accepted unsafe request.

        Returns:
            True when it may have written.
        """
        return self.unsafe(exchange) and exchange.response.status < 400


class AfterUnsafe(AfterTraffic):
    """Reset after any unsafe request, whatever its status."""

    NAME: ClassVar[str] = "after unsafe"

    def changes(self, exchange: Exchange) -> bool:
        """Any unsafe request.

        Returns:
            True when the method is unsafe.
        """
        return self.unsafe(exchange)


class Once(AfterTraffic):
    """Reset before the first test only, whatever the tests send."""

    NAME: ClassVar[str] = "once"
    ERRORS_COUNT: ClassVar[bool] = False

    def changes(self, exchange: Exchange) -> bool:
        """Nothing counts.

        Returns:
            False.
        """
        return False


class AfterDifference(Once):
    """Reset before the first test, then only to run a test again whose outcome differs from its recorded one.

    This follows Haftmann, Kossmann and Kreutz (CIDR 2005), who reset and rerun a test when it fails.
    """

    NAME: ClassVar[str] = "after a difference"

    def __init__(self, outcomes: dict[JavaTest, Outcome]) -> None:
        """Keep the outcome of each test in the reference recording."""
        super().__init__()
        self._outcomes = outcomes

    @classmethod
    def of(cls, recording: Recording, writes: frozenset[str] = frozenset()) -> Self:
        """Take the outcomes of a recording. Named writes don't matter here, since no traffic counts.

        Returns:
            The policy.
        """
        return cls({record.test: record.outcome for record in recording.records()})

    def again(self, record: RecordedTest) -> bool:
        """Run a test again when the recording has another outcome for it.

        Returns:
            True for a reset and a second run.
        """
        expected = self._outcomes.get(record.test)
        return expected is not None and expected != record.outcome


class ResetPolicies:
    """The reset policies by the name the command line takes. Each call makes a fresh policy without history."""

    CHOICES: ClassVar[dict[str, Callable[[Recording, frozenset[str]], ResetPolicy]]] = {
        "every-test": lambda recording, writes: EveryTest(),
        "every-class": lambda recording, writes: EveryClass(),
        "after-writes": lambda recording, writes: AfterWrites(writes),
        "after-unsafe": lambda recording, writes: AfterUnsafe(writes),
        "once": lambda recording, writes: Once(),
        "after-difference": AfterDifference.of,
    }

    @classmethod
    def make(cls, name: str, recording: Recording, writes: frozenset[str] = frozenset()) -> ResetPolicy:
        """Build a fresh policy. Only `after-difference` reads the reference recording.

        Only `after-writes` and `after-unsafe` use `writes`, the requests like `GET /reset` that count as unsafe.

        Returns:
            The policy.

        Raises:
            KeyError: If no policy has this name.
        """
        if name not in cls.CHOICES:
            raise KeyError(f"No reset policy {name!r}. Known policies: {', '.join(cls.CHOICES)}")
        return cls.CHOICES[name](recording, writes)

    @staticmethod
    def write(text: str) -> str:
        """Read one named write from the command line, like `get /reset`, into the form the policies match.

        Returns:
            The method in capitals, one space and the path without its query.

        Raises:
            ValueError: If the text is not a safe method and a path starting with a slash.
        """
        parts = text.split()
        if len(parts) != 2 or not parts[1].startswith("/"):
            raise ValueError(f"Name a write as a method and a path, like 'GET /reset', not {text!r}")
        method = parts[0].upper()
        if method not in AfterTraffic.SAFE_METHODS:
            safe = ", ".join(sorted(AfterTraffic.SAFE_METHODS))
            raise ValueError(f"Name a write with one of {safe}, since other methods already count, not {text!r}")
        return f"{method} {urlsplit(parts[1]).path}"
