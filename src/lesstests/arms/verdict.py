"""A verdict of the reading rule that can wait for evidence instead of guessing."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True, slots=True)
class Verdict:
    """Yes, no, or pending with the reason. Missing evidence makes a verdict pending, never yes.

    `Verdict(True)` is yes and `Verdict(False, reason)` is no.
    """

    value: bool | None
    reason: str = ""

    @classmethod
    def pending(cls, reason: str) -> Self:
        """Make a verdict that waits for the evidence named in `reason`.

        Returns:
            A pending verdict.
        """
        return cls(None, reason)

    @classmethod
    def bound(cls, low: int, high: int, need: int, reason: str) -> Self:
        """Decide `count >= need` when only `low <= count <= high` is known.

        Returns:
            Yes when even the low end reaches `need`, no when even the high end misses it, else pending.
        """
        if low >= need:
            return cls(True)
        return cls(False) if high < need else cls.pending(reason)

    @classmethod
    def all(cls, verdicts: Iterable["Verdict"]) -> "Verdict":
        """Join like `and`. A no wins over pending, so a run that already failed is not left waiting.

        Returns:
            The first no, else the first pending, else yes.
        """
        found = list(verdicts)
        for wanted in (False, None):
            if match := next((verdict for verdict in found if verdict.value is wanted), None):
                return match
        return Verdict(True)

    @property
    def word(self) -> str:
        """The verdict as a table shows it, like `pending: only 3 of 5 healthy runs measured`."""
        if self.value is None:
            return f"pending: {self.reason}"
        return "yes" if self.value else "no"
