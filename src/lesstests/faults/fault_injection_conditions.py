"""Limit a fault family to one case of its operation."""

import gzip
import json
import zlib
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, ClassVar, Self

from lesstests.api_traffic.request_response import Exchange


class CaseRule(ABC):
    """Choose the answers of a family that get its change."""

    __slots__ = ()

    KEY: ClassVar[str]

    # A deeper rule would overflow the stack when it is compared or saved, and no real request needs it.
    DEPTH: ClassVar[int] = 8

    @abstractmethod
    def allows(self, request: Any, values: Sequence[Any]) -> bool:
        """Check one answer that the family matches.

        Args:
            request: The decoded JSON body of the request, or None.
            values: The true values at the places the family changes.

        Returns:
            Whether this answer gets the change.
        """

    @abstractmethod
    def to_dict(self) -> dict[str, Any]:
        """Turn the rule into JSON friendly data.

        Returns:
            One key that names the kind of rule, with its values.
        """

    @classmethod
    @abstractmethod
    def read(cls, raw: Any) -> Self:
        """Read the values saved under the key of this kind.

        Returns:
            The rule.

        Raises:
            ValueError: If the values do not fit this kind.
        """

    @staticmethod
    def from_dict(raw: Any) -> "CaseRule":
        """Read a rule saved by `to_dict`.

        Returns:
            The rule of the kind that the key names.

        Raises:
            ValueError: If the data is not one known kind of rule with its values.
        """
        kinds: dict[str, type[CaseRule]] = {kind.KEY: kind for kind in (RequestValues, TrueValue)}
        if not isinstance(raw, dict) or len(raw) != 1 or not raw.keys() <= kinds.keys():
            raise ValueError(f"A case rule has exactly one of {', '.join(kinds)}, not {raw!r}")
        key, values = next(iter(raw.items()))
        return kinds[key].read(CaseRule._strict(values))

    @classmethod
    def _strict(cls, value: Any, depth: int = 0) -> Any:
        """Check the saved values of a rule and turn each exact decimal into a float.

        Returns:
            The values with plain JSON numbers.

        Raises:
            ValueError: If the values nest too deep, or hold a number that a float cannot hold exactly.
        """
        if isinstance(value, (dict, list)) and depth >= cls.DEPTH:
            raise ValueError(f"A case rule nests deeper than {cls.DEPTH} levels")
        if isinstance(value, dict):
            return {name: cls._strict(member, depth + 1) for name, member in value.items()}
        if isinstance(value, list):
            return [cls._strict(item, depth + 1) for item in value]
        return cls.number(str(value)) if isinstance(value, (float, Decimal)) else value

    @staticmethod
    def number(token: str) -> float:
        """Read a decimal number of a saved rule. A float holds it, so saving writes a JSON number again.

        Returns:
            The number.

        Raises:
            ValueError: If a float cannot hold the number exactly, or the token is not a number.
        """
        value = float(token)
        if not Decimal(repr(value)).is_finite() or Decimal(repr(value)) != Decimal(token):
            raise ValueError(f"Cannot keep the number {token} exactly")
        return value

    @staticmethod
    def exact(token: str) -> Decimal | float:
        """Read a number of a plan file with its exact value.

        Returns:
            The decimal, or a float for a token that no decimal can hold, such as NaN with a huge exponent.
        """
        try:
            return Decimal(token)
        except ArithmeticError:
            return float(token)

    @staticmethod
    def _refuse(token: str) -> Any:
        """Refuse NaN and the infinities, which are no JSON.

        Raises:
            ValueError: Always.
        """
        raise ValueError(f"{token} is not JSON")

    @classmethod
    def request_of(cls, exchange: Exchange) -> Any:
        """Decode the JSON body of a request, after gzip when the request says so. Decimals stay exact.

        Returns:
            The decoded value, or None when the body is not JSON or has an encoding the tool can't decode.
        """
        data = exchange.request.body.data
        headers = (value for name, value in exchange.request.headers.pairs if name.lower() == "content-encoding")
        codings = [coding.strip().lower() for value in headers for coding in value.split(",")]
        codings = [coding for coding in codings if coding not in ("", "identity")]
        if codings not in ([], ["gzip"]):
            return None
        try:
            text = gzip.decompress(data) if codings else data
            return json.loads(text, parse_float=Decimal, parse_constant=cls._refuse)
        except (OSError, EOFError, zlib.error, ArithmeticError, ValueError, RecursionError):
            return None

    @classmethod
    def same(cls, left: Any, right: Any) -> bool:
        """Compare two JSON values, also inside objects and lists. A boolean never equals a number, and 1 equals 1.0.

        Returns:
            Whether both stand for the same value.
        """
        if isinstance(left, bool) or isinstance(right, bool):
            return left is right
        if isinstance(left, (int, float, Decimal)) and isinstance(right, (int, float, Decimal)):
            # The shortest text of a float is the number that the JSON spelled, so 0.1 is not 0.1000000000000000055.
            exact = [Decimal(repr(side)) if isinstance(side, float) else side for side in (left, right)]
            return exact[0] == exact[1]
        if isinstance(left, dict) and isinstance(right, dict):
            return left.keys() == right.keys() and all(cls.same(value, right[name]) for name, value in left.items())
        if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
            return len(left) == len(right) and all(map(cls.same, left, right))
        return type(left) is type(right) and left == right


@dataclass(frozen=True, slots=True)
class RequestValues(CaseRule):
    """Allow the answers to requests whose JSON body has every one of these top level values."""

    values: tuple[tuple[str, Any], ...]

    KEY: ClassVar[str] = "request"

    def allows(self, request: Any, values: Sequence[Any]) -> bool:
        """Look for every value of the rule in the request. More fields in the request do not matter.

        Returns:
            Whether the request carries the case.
        """
        return isinstance(request, dict) and all(
            name in request and self.same(request[name], value) for name, value in self.values
        )

    def to_dict(self) -> dict[str, Any]:
        """Write the values as one object.

        Returns:
            The field names with their values under `request`.
        """
        return {self.KEY: dict(self.values)}

    @classmethod
    def read(cls, raw: Any) -> Self:
        """Read the object of field names and values.

        Returns:
            The rule, with its fields in name order.

        Raises:
            ValueError: If the values are not an object with at least one field.
        """
        if not isinstance(raw, dict) or not raw:
            raise ValueError(f"A request rule needs an object with at least one field, not {json.dumps(raw)}")
        return cls(tuple(sorted(raw.items())))


@dataclass(frozen=True, slots=True)
class TrueValue(CaseRule):
    """Allow the answers in which the changed field has this value before the change."""

    value: Any

    KEY: ClassVar[str] = "true_value"

    def allows(self, request: Any, values: Sequence[Any]) -> bool:
        """Look for the value at any place the family changes. One hit allows the whole answer.

        Returns:
            Whether the answer holds the case.
        """
        return any(self.same(value, self.value) for value in values)

    def to_dict(self) -> dict[str, Any]:
        """Write the value.

        Returns:
            The value under `true_value`.
        """
        return {self.KEY: self.value}

    @classmethod
    def read(cls, raw: Any) -> Self:
        """Read the saved value.

        Returns:
            The rule.
        """
        return cls(raw)
