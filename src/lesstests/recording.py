"""The recording of a suite run: every test with its outcome and its requests."""

import json
import os
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Self

from lesstests.http_exchange import Exchange


class Outcome(StrEnum):
    """How a test ended."""

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(slots=True)
class RecordedTest:
    """What one test did. `errors` holds the requests that got no full answer."""

    name: str
    outcome: Outcome = Outcome.PASSED
    seconds: float = 0.0
    exchanges: list[Exchange] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Turn the test into JSON friendly data.

        Returns:
            The test as a dict.
        """
        return {
            "test": self.name,
            "outcome": self.outcome.value,
            "seconds": round(self.seconds, 3),
            "exchanges": [exchange.to_dict() for exchange in self.exchanges],
            "errors": self.errors,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a test written by `to_dict`.

        Returns:
            The test.
        """
        exchanges = [Exchange.from_dict(exchange) for exchange in raw["exchanges"]]
        return cls(raw["test"], Outcome(raw["outcome"]), raw.get("seconds", 0.0), exchanges, raw.get("errors", []))


@dataclass(slots=True)
class SuiteRecording:
    """The tests of one run in the order they ran, and what is needed to run them again."""

    FILE = "recording.jsonl"

    tests: list[RecordedTest]
    settings: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0
    resets: int = 0
    outside: int = 0

    @property
    def requests(self) -> dict[str, int]:
        """The number of requests each test sent."""
        return {test.name: len(test.exchanges) for test in self.tests}

    @property
    def passed(self) -> list[RecordedTest]:
        """The tests that passed."""
        return [test for test in self.tests if test.outcome is Outcome.PASSED]

    def red(self, names: Collection[str]) -> list[str]:
        """Find which of some tests did not pass here, a missing test included.

        Returns:
            Their names in the given order.
        """
        passed = {test.name for test in self.passed}
        return [name for name in names if name not in passed]

    def save(self, folder: Path) -> Path:
        """Write one line with the run and one line per test. Only the owner can read the file.

        Returns:
            The file.
        """
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / self.FILE
        head = {
            "settings": self.settings,
            "seconds": round(self.seconds, 3),
            "resets": self.resets,
            "outside": self.outside,
        }

        # A stop halfway must not leave a file that looks like a full recording.
        part = path.with_suffix(".part")
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            file.write(json.dumps(head) + "\n")
            file.writelines(json.dumps(test.to_dict()) + "\n" for test in self.tests)
        return part.replace(path)

    @classmethod
    def load(cls, folder: Path) -> Self:
        """Read a recording written by `save`.

        Returns:
            The recording.
        """
        with (folder / cls.FILE).open(encoding="utf-8") as file:
            head = json.loads(next(file))
            return cls([RecordedTest.from_dict(json.loads(line)) for line in file], **head)
