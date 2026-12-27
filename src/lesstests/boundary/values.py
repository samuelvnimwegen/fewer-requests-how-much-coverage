"""Turns the limits of one request value into the values to try: edges, off points and random valid values."""

import math
import re
import string
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from fractions import Fraction
from random import Random
from typing import Any, ClassVar, Self

from lesstests.api_traffic.parameter_constraints import Limits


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
    documented: bool = True

    MAX_LENGTH: ClassVar[int] = 8192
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
        documented = limits is not None
        limits = limits or Limits()
        kind = Kind(limits.kind) if limits.kind else Kind.of(sent, text)
        return cls(kind, limits, sent, documented) if kind is not None else None

    @property
    def _numeric(self) -> bool:
        return self.kind in (Kind.INTEGER, Kind.NUMBER)

    def accepts(self, value: Any) -> bool:
        """Check the scalar that would be written to the request.

        Returns:
            Whether the value has the chosen type and satisfies every known rule.
        """
        limits = self.limits
        if limits.skip or value is None:
            return False
        if limits.listed and not any(
            isinstance(value, bool) == isinstance(v, bool) and value == v for v in limits.listed
        ):
            return False
        if self.kind is Kind.BOOLEAN:
            return isinstance(value, bool)
        if self.kind is Kind.STRING:
            if not isinstance(value, str) or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
                return False
            if limits.calendar:
                pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
                if limits.calendar == "date-time":
                    pattern += r"T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
                if not re.fullmatch(pattern, value):
                    return False
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    return False
            return len(value) >= (limits.shortest or 0) and (limits.longest is None or len(value) <= limits.longest)
        if type(value) not in (int, float) or isinstance(value, float) and not math.isfinite(value):
            return False
        if self.kind is Kind.INTEGER and type(value) is not int:
            return False
        number = Fraction(str(value))
        if limits.multiple and number % limits.multiple:
            return False
        for _, bound, opened, sign in self._bounds():
            if bound is not None:
                distance = sign * (number - Fraction(str(bound)))
                if distance < 0 or opened and not distance:
                    return False
        return True

    def _bounds(self) -> tuple[tuple[str, float | None, bool, int], ...]:
        limits = self.limits
        return ("lowest", limits.lowest, limits.open_low, 1), ("highest", limits.highest, limits.open_high, -1)

    @property
    def _step(self) -> Fraction | None:
        multiple = self.limits.multiple
        if self.kind is Kind.INTEGER:
            return Fraction(multiple.numerator if multiple else 1)
        return multiple

    @staticmethod
    def _scalar(number: Fraction) -> int | float:
        if number.denominator == 1:
            return number.numerator
        return float(number)

    def _near(self, bound: float, opened: bool, sign: int, inside: bool) -> float | None:
        try:
            if step := self._step:
                position = sign * Fraction(str(bound)) / step
                first = math.floor(position) + 1 if opened else math.ceil(position)
                return self._scalar(sign * (first if inside else first - 1) * step)
            if inside != opened:
                return bound
            direction = sign if inside else -sign
            if type(bound) is int and abs(bound) > 2**53:
                return bound + direction
            return math.nextafter(bound, direction * math.inf)
        except OverflowError:
            return None

    def for_path(self) -> Self:
        """Require one nonempty path segment.

        Returns:
            The domain with the additional length constraint.
        """
        if self.kind is Kind.STRING and not self.limits.listed and not self.limits.calendar:
            return replace(self, limits=replace(self.limits, shortest=max(1, self.limits.shortest or 0)))
        return self

    def _date(self, days: int) -> str:
        value = (date(1970, 1, 1) + timedelta(days=days)).isoformat()
        return value if self.limits.calendar == "date" else value + "T00:00:00Z"

    def edges(self) -> list[Edge]:
        """Find the valid values on the limits.

        Returns:
            The distinct values that pass every rule.
        """
        return self._points(True)

    def off_points(self) -> list[Edge]:
        """Find the values outside a limit.

        Returns:
            Invalid points for a described value. Undocumented fallback probes have no validity claim.
        """
        if not self.documented:
            return [Edge("fallback", value) for value in self.FALLBACK_OFF[self.kind]]
        return self._points(False)

    def _points(self, inside: bool) -> list[Edge]:
        limits = self.limits
        if limits.skip:
            return []
        found: list[Edge] = []
        if limits.listed:
            if inside:
                for value in limits.listed:
                    if self.kind is Kind.INTEGER and isinstance(value, float) and value.is_integer():
                        value = int(Fraction(str(value)))
                    found.append(Edge("listed", value))
            elif self.kind is Kind.STRING:
                longest = max((v for v in limits.listed if isinstance(v, str)), key=len, default="")
                found.append(Edge("listed", longest + "x"))
            elif self._numeric:
                numbers = [v for v in limits.listed if type(v) in (int, float) and (type(v) is int or math.isfinite(v))]
                found.append(Edge("listed", math.floor(max(numbers, default=0)) + 1))
            else:
                found.extend(Edge("listed", v) for v in (False, True))
        if self._numeric:
            for name, bound, opened, sign in self._bounds():
                if bound is not None:
                    found.append(Edge(name, self._near(bound, opened, sign, inside)))
        elif limits.calendar:
            if inside and not limits.listed:
                found.append(Edge("fallback", self._date(0)))
        elif self.kind is Kind.STRING:
            sent = self.sent if isinstance(self.sent, str) else ""
            for name, length, delta in (("shortest", limits.shortest, -1), ("longest", limits.longest, 1)):
                if length is not None:
                    size = length if inside else length + delta
                    if 0 <= size <= self.MAX_LENGTH:
                        found.append(Edge(name, sent[:size].ljust(size, "a")))
        if inside and not found and not limits.listed:
            found.extend(Edge("fallback", value) for value in self.FALLBACK[self.kind])
        kept = []
        seen = set()
        for edge in found:
            value = edge.value
            if value is None or isinstance(value, float) and not math.isfinite(value):
                continue
            if isinstance(value, str) and len(value) > self.MAX_LENGTH:
                continue
            if self.accepts(value) == inside and value not in seen:
                kept.append(edge)
                seen.add(value)
        return kept

    def random(self, rng: Random) -> Any:
        """Draw a reproducible value inside every limit.

        Returns:
            A valid value or None when no safe draw was found.
        """
        limits = self.limits
        if limits.skip:
            return None
        edges = self.edges()
        if not limits.listed:
            if self._numeric:
                value = self._draw_number(rng)
            elif limits.calendar:
                value = self._date(rng.randrange(36525))
            elif self.kind is Kind.BOOLEAN:
                value = rng.choice((False, True))
            else:
                low = limits.shortest or 0
                high = min(
                    limits.longest if limits.longest is not None else max(low, self.RANDOM_LONGEST), self.MAX_LENGTH
                )
                if low > high:
                    return None
                length = rng.randint(max(low, min(1, high)), high)
                value = "".join(rng.choices(self.LETTERS, k=length))
            if self.accepts(value):
                return value
        return rng.choice(edges).value if edges else None

    def _draw_number(self, rng: Random) -> float | None:
        limits = self.limits
        low = self.RANDOM_LOWEST if limits.lowest is None else limits.lowest
        high = max(low, self.RANDOM_HIGHEST) if limits.highest is None else limits.highest
        if limits.lowest is None:
            low = min(low, high)
        if low > high:
            return None
        if step := self._step:
            left, right = Fraction(str(low)) / step, Fraction(str(high)) / step
            start = math.floor(left) + 1 if limits.open_low else math.ceil(left)
            end = math.ceil(right) - 1 if limits.open_high else math.floor(right)
            if end < start:
                return None
            try:
                return self._scalar(step * rng.randint(start, end))
            except OverflowError:
                return None
        if limits.lowest is None and limits.highest is None:
            return rng.randint(self.RANDOM_LOWEST, self.RANDOM_HIGHEST)
        try:
            weight = rng.random()
            return low * (1 - weight) + high * weight
        except OverflowError:
            return None
