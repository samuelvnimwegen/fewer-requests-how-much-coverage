"""The order in which a run takes the tests of a recording."""

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from lesstests.privacy import write_private
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest


@dataclass(frozen=True, slots=True)
class RunOrder:
    """The tests of one run, in the order they run."""

    tests: tuple[JavaTest, ...]

    @classmethod
    def of(cls, recording: Recording) -> Self:
        """Take every recorded test, sorted by id, which is the order Record runs a TestNG suite in.

        Returns:
            The order.
        """
        return cls(tuple(record.test for record in recording.records()))

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read one test id per line. Blank lines count for nothing.

        Returns:
            The order.

        Raises:
            ValueError: If a test appears twice.
        """
        ids = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(set(ids)) != len(ids):
            raise ValueError(f"{path} names a test more than once")
        return cls(tuple(JavaTest.from_id(test_id) for test_id in ids))

    def shuffled(self, seed: int) -> Self:
        """Shuffle the tests with a seeded generator, so the same seed gives the same order.

        Returns:
            The new order.
        """
        tests = list(self.tests)
        random.Random(seed).shuffle(tests)
        return type(self)(tuple(tests))

    def text(self) -> str:
        """Write one test id per line.

        Returns:
            The text.
        """
        return "".join(f"{test.id}\n" for test in self.tests)

    def save(self, path: Path) -> None:
        """Write the order to a file that `load` reads back."""
        path.parent.mkdir(parents=True, exist_ok=True)
        write_private(path, self.text())
