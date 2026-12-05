"""Limit a fault family to one case of its operation."""

import json
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Self

from lesstests.http.exchange import Exchange


class CaseRule(ABC):
    """Choose the answers of a family that get its change."""

    KEY: ClassVar[str]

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
        """

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> "CaseRule":
        """Read a rule saved by `to_dict`.

        Returns:
            The rule of the kind that the key names.

        Raises:
            ValueError: If no kind of rule has this key.
        """
        kinds: tuple[type[CaseRule], ...] = (RequestValues, TrueValue)
        for kind in kinds:
            if kind.KEY in raw:
                return kind.read(raw[kind.KEY])
        raise ValueError(f"Unknown case rule: {', '.join(sorted(raw))}")

    @staticmethod
    def request_of(exchange: Exchange) -> Any:
        """Decode the JSON body of a request.

        Returns:
            The decoded value, or None when the body is not JSON.
        """
        try:
            return json.loads(exchange.request.body.data)
        except (ValueError, RecursionError):
            return None

    @staticmethod
    def same(left: Any, right: Any) -> bool:
        """Compare two JSON values. A boolean never equals a number, and 1 equals 1.0.

        Returns:
            Whether both stand for the same value.
        """
        if isinstance(left, bool) or isinstance(right, bool):
            return left is right
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            return left == right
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
        """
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
