"""Turns the limits of one request value into the values to try: edges, off points and random valid values."""

import random
import re
import string
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Self

from lesstests.http.limits import Limits


class Kind(StrEnum):
    """The type of a request value."""

    INTEGER = "integer"
    NUMBER = "number"
    STRING = "string"
    BOOLEAN = "boolean"

    @classmethod
    def of(cls, sent: Any, text: bool) -> Self | None:
        """Read the type from the value a test sent. `text` says it travelled as text, in a query or a path.

        Returns:
            The type, or None for a value without one, like null.
        """
        if isinstance(sent, bool):
            return cls("boolean")
        if isinstance(sent, int) or (text and isinstance(sent, str) and re.fullmatch(r"-?\d+", sent)):
            return cls("integer")
        if isinstance(sent, float) or (text and isinstance(sent, str) and re.fullmatch(r"-?\d+\.\d+", sent)):
            return cls("number")
        return cls("string") if isinstance(sent, str) else None


@dataclass(frozen=True, slots=True)
class Edge:
    """One value to try, with the limit it belongs to: `lowest`, `highest`, `shortest`, `longest`, `listed`.

    The limit is `fallback` when the description gives none.
    """

    limit: str
    value: Any


@dataclass(frozen=True, slots=True)
class ValueDomain:
    """The type and limits of one request value, next to the value the test sent.

    Example: an integer from 1 to 10 has the edges 1 and 10, the off points 0 and 11, and random values in between.
    """

    kind: Kind
    limits: Limits
    sent: Any

    FALLBACK: ClassVar[dict[Kind, tuple[Any, ...]]] = {
        Kind.INTEGER: (0, 1),
        Kind.NUMBER: (0, 1),
        Kind.STRING: ("",),
        # The scope lists 0, 1 and the empty string. For a boolean, false and true stand in for 0 and 1.
        Kind.BOOLEAN: (False, True),
    }
    FALLBACK_OFF: ClassVar[dict[Kind, tuple[Any, ...]]] = {
        Kind.INTEGER: (-1,),
        Kind.NUMBER: (-1,),
        Kind.STRING: ("a" * 1000,),
        Kind.BOOLEAN: (),
    }

    # A random value without limits stays in what a 32 bit integer and a short text field hold.
    RANDOM_LOWEST: ClassVar[int] = -(2**31)
    RANDOM_HIGHEST: ClassVar[int] = 2**31 - 1
    RANDOM_LONGEST: ClassVar[int] = 20
    LETTERS: ClassVar[str] = string.ascii_letters + string.digits

    @classmethod
    def of(cls, sent: Any, limits: Limits | None, text: bool = False) -> Self | None:
        """Build the domain of a sent value. The described type wins over the type of the value.

        Returns:
            The domain, or None when neither the description nor the value gives a type.
        """
        limits = limits or Limits()
        kind = Kind(limits.kind) if limits.kind else Kind.of(sent, text)
        return cls(kind, limits, sent) if kind is not None else None

    @property
    def _numeric(self) -> bool:
        return self.kind in (Kind.INTEGER, Kind.NUMBER)

    def edges(self) -> list[Edge]:
        """List the values on the limits, or the fallback values when the description gives no limit.

        Returns:
            The edges, without repeats.
        """
        limits = self.limits
        found = [Edge("listed", value) for value in limits.listed]
        if self._numeric:
            found += [Edge(name, self._number(limit)) for name, limit in self._span() if limit is not None]
        if self.kind is Kind.STRING:
            found += [Edge(name, self._text(length)) for name, length in self._lengths() if length is not None]
        if not limits.bounded:
            found = [Edge("fallback", value) for value in self.FALLBACK[self.kind]]
        return self._unique(found)

    def off_points(self) -> list[Edge]:
        """List the nearest values on the wrong side of each limit.

        Returns:
            The off points, without repeats.
        """
        limits = self.limits
        if not limits.bounded:
            return [Edge("fallback", value) for value in self.FALLBACK_OFF[self.kind]]
        found: list[Edge] = []
        if limits.listed and self.kind is not Kind.BOOLEAN:
            found.append(Edge("listed", self._unlisted()))
        if self._numeric:
            steps = zip(self._span(), (-1, 1), strict=True)
            found += [Edge(name, self._number(limit + step)) for (name, limit), step in steps if limit is not None]
        if self.kind is Kind.STRING:
            steps = zip(self._lengths(), (-1, 1), strict=True)
            found += [
                Edge(name, self._text(length + step))
                for (name, length), step in steps
                if length is not None and length + step >= 0
            ]
        return self._unique(found)

    def random(self, rng: random.Random) -> Any:
        """Draw one valid value: of the right type and inside the limits when there are any.

        Returns:
            The value.
        """
        limits = self.limits
        if limits.listed:
            return rng.choice(limits.listed)
        if self.kind is Kind.BOOLEAN:
            return rng.choice((False, True))
        if self._numeric:
            lowest = self.RANDOM_LOWEST if limits.lowest is None else limits.lowest
            highest = max(lowest, self.RANDOM_HIGHEST) if limits.highest is None else limits.highest
            lowest = min(lowest, highest)

            # A number without any limit is drawn the same way as an integer, from the 32 bit range.
            if self.kind is Kind.INTEGER or (limits.lowest is None and limits.highest is None):
                return rng.randint(int(lowest), int(highest))
            return round(rng.uniform(lowest, highest), 6)
        shortest = 1 if limits.shortest is None else limits.shortest
        longest = max(shortest, self.RANDOM_LONGEST) if limits.longest is None else limits.longest
        length = rng.randint(min(shortest, longest), longest)
        return "".join(rng.choice(self.LETTERS) for _ in range(length))

    def _span(self) -> tuple[tuple[str, float | None], tuple[str, float | None]]:
        return ("lowest", self.limits.lowest), ("highest", self.limits.highest)

    def _lengths(self) -> tuple[tuple[str, int | None], tuple[str, int | None]]:
        return ("shortest", self.limits.shortest), ("longest", self.limits.longest)

    def _number(self, value: float) -> float:
        return int(value) if self.kind is Kind.INTEGER else value

    def _text(self, length: int) -> str:
        """Cut or fill the sent text to a length, so the value keeps the look the test gave it.

        Returns:
            A text of exactly that length.
        """
        sent = self.sent if isinstance(self.sent, str) else ""
        return (sent + "a" * length)[:length]

    def _unlisted(self) -> Any:
        """Make a value of the same type that the list does not hold.

        Returns:
            The longest listed text with one more letter, or one above the highest listed number.
        """
        listed = self.limits.listed
        if self._numeric:
            return self._number(max((value for value in listed if isinstance(value, (int, float))), default=0) + 1)
        return max((str(value) for value in listed), key=len) + "x"

    @staticmethod
    def _unique(edges: list[Edge]) -> list[Edge]:
        """Drop an edge whose value came up before, like a lowest that is also a listed value.

        Returns:
            The first edge of each value.
        """
        seen: list[tuple[type, Any]] = []
        kept = []
        for edge in edges:
            # True equals 1 in Python, so the type is part of the comparison.
            key = (type(edge.value), edge.value)
            if key not in seen:
                seen.append(key)
                kept.append(edge)
        return kept
