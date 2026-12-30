"""What a pick has to keep, and who reads it from the tests."""

from typing import Protocol

type Item = tuple[str, ...]


class ItemReader(Protocol):
    """One answer to the question what counts. A new rule is a new class with this method."""

    def per_test(self) -> dict[str, frozenset[Item]]:
        """Collect the items of every test, by test name."""
        ...
