"""Define response fault families and the edits allowed for each kind of value."""

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any, Self

from lesstests.api_traffic.request_response import Exchange
from lesstests.faults.fault_injection_conditions import CaseRule

type FieldPath = tuple[str | None, ...]


@dataclass(frozen=True, slots=True)
class FaultFamily:
    """A response location shared by tests calling the same operation. A rule limits it to one case."""

    operation: str
    command: str | None
    status: int
    path: FieldPath
    change: str
    rule: CaseRule | None = None

    @property
    def kind(self) -> str:
        """Group scalar variants for the report.

        Returns:
            The edit kind across scalar types.
        """
        return "wrong value" if self.change in WrongValue.VARIANTS.values() else self.change

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> Self:
        """Read one family from the saved inventory. Only a missing `rule` key means no rule.

        Returns:
            The fault to arm at the proxy.
        """
        rule = CaseRule.from_dict(row["rule"]) if "rule" in row else None
        return cls(row["operation"], row["command"], row["status"], tuple(row["path"]), row["change"], rule)

    def to_dict(self) -> dict[str, Any]:
        """Turn the family into JSON friendly data. A family without a rule has no `rule` key.

        Returns:
            The family as a dict.
        """
        row = {
            "operation": self.operation,
            "command": self.command,
            "status": self.status,
            "path": list(self.path),
            "change": self.change,
        }
        return row if self.rule is None else {**row, "rule": self.rule.to_dict()}

    @property
    def whole(self) -> Self:
        """Drop the rule.

        Returns:
            The family of every answer at this location.
        """
        return replace(self, rule=None)

    def allows(self, exchange: Exchange, values: Iterable[Any] = ()) -> bool:
        """Ask the rule about one answer that the family matches.

        Args:
            exchange: The request and the answer of the server.
            values: The true values at the places the family changes.

        Returns:
            Whether this answer gets the change. A family without a rule allows every answer.
        """
        return self.rule is None or self.rule.allows(CaseRule.request_of(exchange), tuple(values))


@dataclass(slots=True)
class Location:
    """A value, its concrete path and its spans in the decoded JSON text."""

    value: Any
    path: tuple[str | int, ...]
    start: int
    end: int
    member_start: int
    member_end: int

    @property
    def identifier(self) -> bool:
        """Check the field name and type.

        Returns:
            Whether this field takes an identifier edit.
        """
        return (
            bool(self.path)
            and isinstance(self.path[-1], str)
            and (self.path[-1].lower() == "id" or self.path[-1].endswith("Id"))
            and type(self.value) in (int, str)
        )


@dataclass(frozen=True, slots=True)
class Edit:
    """The concrete path and exact JSON tokens, with None for a removed member."""

    path: tuple[str | int, ...]
    original: str
    replacement: str | None


@dataclass(frozen=True, slots=True)
class FaultHit:
    """The upstream exchange and all edits made to its response."""

    exchange: Exchange
    edits: tuple[Edit, ...]


class BodyChange(ABC):
    """Recognise eligible values and choose their replacement."""

    @abstractmethod
    def kind(self, location: Location) -> str | None:
        """Check eligibility.

        Returns:
            The family name if the value is eligible.
        """

    @abstractmethod
    def edit(self, location: Location) -> Any:
        """Choose the new value.

        Returns:
            The replacement or None to remove the named member.
        """


class WrongValue(BodyChange):
    """Change a scalar while keeping its JSON type."""

    VARIANTS = {
        bool: "wrong value.boolean",
        str: "wrong value.string",
        int: "wrong value.number",
        float: "wrong value.number",
    }

    def kind(self, location: Location) -> str | None:
        """Choose the edit for this scalar.

        Returns:
            The scalar kind if the replacement differs.
        """
        if location.identifier:
            return None
        value = location.value
        if type(value) in (int, float) and value + 1 == value:
            return None
        return self.VARIANTS.get(type(value))

    def edit(self, location: Location) -> Any:
        """Choose a replacement for this scalar.

        Returns:
            A different scalar of the same type.
        """
        value = location.value
        if isinstance(value, bool):
            changed = not value
        elif isinstance(value, str):
            changed = "changed" if value != "changed" else "other"
        else:
            changed = value + 1
        return changed


class WrongId(BodyChange):
    """Change an identifier while preserving the shape of common string ids."""

    def kind(self, location: Location) -> str | None:
        """Recognise identifier fields.

        Returns:
            The identifier kind for integer and string id fields.
        """
        return "wrong id" if location.identifier else None

    def edit(self, location: Location) -> Any:
        """Change one character of a string id or increment an integer id.

        Returns:
            The changed identifier.
        """
        value = location.value
        if isinstance(value, str):
            match = re.search(r"[0-9a-zA-Z]", value[::-1])
            if match:
                index = len(value) - match.start() - 1
                char = value[index]
                alphabet = "01" if char.isdigit() else "AB" if char.isupper() else "ab"
                replacement = alphabet[1] if char == alphabet[0] else alphabet[0]
                value = value[:index] + replacement + value[index + 1 :]
            else:
                value += "1"
        else:
            value += 1
        return value


class MissingField(BodyChange):
    """Remove a named member, including one whose value is null."""

    def kind(self, location: Location) -> str | None:
        """Recognise named members.

        Returns:
            The missing field kind for object members.
        """
        return "missing field" if location.path and isinstance(location.path[-1], str) else None

    def edit(self, location: Location) -> Any:
        """Remove the member from its object.

        Returns:
            None to remove this member.
        """
        return None


class EmptyList(BodyChange):
    """Empty a list that has at least one item."""

    def kind(self, location: Location) -> str | None:
        """Recognise populated arrays.

        Returns:
            The empty list kind for a populated array.
        """
        return "empty list" if isinstance(location.value, list) and location.value else None

    def edit(self, location: Location) -> Any:
        """Remove the list's items.

        Returns:
            An empty list.
        """
        return []
