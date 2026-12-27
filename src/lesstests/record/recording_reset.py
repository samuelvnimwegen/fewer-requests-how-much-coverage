"""When the service gets reset during a recording."""

from dataclasses import dataclass
from typing import ClassVar, Protocol

from lesstests.api_traffic.request_response import Exchange
from lesstests.record.recorded_test import RecordedTest
from lesstests.subject.java import JavaTest


class ResetPolicy(Protocol):
    """Says before which tests the recorder resets the service."""

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Decide whether the service gets reset before `test`. `previous` is the test this run recorded last.

        Returns:
            True for a reset.
        """
        ...

    def facts(self) -> dict[str, str]:
        """Name the policy for the recording's facts, so a resumed run can't mix two policies.

        Returns:
            The facts, empty for the default, so older recordings still resume.
        """
        ...

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Pick the recorded tests a resumed run has to record again, so they see the same data as before.

        Returns:
            The tests to record again.
        """
        ...

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Take in the traffic the proxy saw, for a policy that resets only after some kinds of requests."""
        ...

    def again(self, record: RecordedTest) -> bool:
        """Decide whether a test that just ran gets a reset and a second run, which replaces its record.

        Returns:
            True for a reset and a second run.
        """
        ...


class EveryTest:
    """Reset before every test, so each one starts from the same data."""

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Always reset.

        Returns:
            True.
        """
        return True

    def facts(self) -> dict[str, str]:
        """The default, so nothing to store.

        Returns:
            No facts.
        """
        return {}

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Nothing, since every test starts from a reset anyway.

        Returns:
            No tests.
        """
        return set()

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Ignore the traffic, since the next test gets a reset anyway."""

    def again(self, record: RecordedTest) -> bool:
        """Never run a test twice.

        Returns:
            False.
        """
        return False


class EveryClass:
    """Reset before the first test of each class, for a service whose reset takes too long to do per test.

    The tests of one class still run alone, each in its own JVM, but they see what the earlier ones left behind.
    """

    NAME: ClassVar[str] = "every class"

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Reset when the class changes, and before the first test of a run.

        Returns:
            True for a reset.
        """
        return previous is None or previous.class_name != test.class_name

    def facts(self) -> dict[str, str]:
        """Store the policy.

        Returns:
            The facts.
        """
        return {"reset": self.NAME}

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Every recorded test of a class that a stopped run left half done.

        Its remaining tests would start from a reset, without what the earlier ones left behind.

        Returns:
            The tests to record again.
        """
        unfinished = {test.class_name for test in tests if test not in recorded}
        return {test for test in recorded if test.class_name in unfinished}

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Ignore the traffic, since only the class decides."""

    def again(self, record: RecordedTest) -> bool:
        """Never run a test twice.

        Returns:
            False.
        """
        return False


@dataclass(frozen=True, slots=True)
class ResetTime:
    """One reset of the service, the test it came before and how long it took."""

    before: JavaTest
    seconds: float
