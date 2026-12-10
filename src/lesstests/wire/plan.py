"""The plan for one test run: which request values the proxy replaces and which requests it adds."""

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Self


@dataclass(frozen=True, slots=True)
class Place:
    """Where one value sits in a request.

    A query value is `("status", 0)`, the name and which of its repeats. A path value is `("petId",)`, the name in
    the route of the operation. A body value is its path in the JSON, like `(0, "username")`.
    """

    location: str
    path: tuple[str | int, ...]

    QUERY = "query"
    PATH = "path"
    BODY = "body"

    @property
    def name(self) -> str:
        """The field name the value goes by, like `petId`, empty for a value without one."""
        if self.location == self.QUERY:
            return str(self.path[0])
        return next((key for key in reversed(self.path) if isinstance(key, str)), "")

    def to_dict(self) -> dict[str, Any]:
        """Turn the place into JSON friendly data.

        Returns:
            The place as a dict.
        """
        return {"location": self.location, "path": list(self.path)}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a place saved by `to_dict`.

        Returns:
            The place.
        """
        return cls(raw["location"], tuple(raw["path"]))


@dataclass(frozen=True, slots=True)
class Change:
    """A new value for one place of a request. With `remove` the value leaves the request instead.

    Only an extra request can remove a value. An `Edit` refuses such a change.
    """

    place: Place
    value: Any
    remove: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Turn the change into JSON friendly data.

        Returns:
            The change as a dict.
        """
        return {"place": self.place.to_dict(), "value": self.value, **({"remove": True} if self.remove else {})}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a change saved by `to_dict`.

        Returns:
            The change.
        """
        return cls(Place.from_dict(raw["place"]), raw["value"], bool(raw.get("remove")))


@dataclass(frozen=True, slots=True)
class Edit:
    """One value the proxy replaces in a request of the test.

    `position` is the place of the request in the test, 0 for its first one. `operation` is what that request is
    expected to be, like `GET /pet/{petId}`. The edit is skipped and logged when another request shows up there.
    """

    position: int
    operation: str
    change: Change

    def __post_init__(self) -> None:
        """Refuse a removal, which the proxy would send as `null` and log as made.

        Raises:
            ValueError: When the change has `remove`.
        """
        if self.change.remove:
            raise ValueError("an edit cannot remove a value, only an extra request can")

    def to_dict(self) -> dict[str, Any]:
        """Turn the edit into JSON friendly data.

        Returns:
            The edit as a dict.
        """
        return {"position": self.position, "operation": self.operation, **self.change.to_dict()}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read an edit saved by `to_dict`.

        Returns:
            The edit.
        """
        return cls(raw["position"], raw["operation"], Change.from_dict(raw))


@dataclass(frozen=True, slots=True)
class Extra:
    """A request the proxy sends by itself, which the test never sees.

    It is a copy of the request at `position`, as the test sent it, with the changes applied. The proxy sends it
    after the service answered that request and before the test gets its answer. `tag` names it in the log.
    """

    position: int
    operation: str
    changes: tuple[Change, ...] = ()
    tag: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Turn the extra request into JSON friendly data.

        Returns:
            The extra request as a dict.
        """
        return {
            "position": self.position,
            "operation": self.operation,
            "changes": [change.to_dict() for change in self.changes],
            "tag": self.tag,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read an extra request saved by `to_dict`.

        Returns:
            The extra request.
        """
        changes = tuple(Change.from_dict(change) for change in raw["changes"])
        return cls(raw["position"], raw["operation"], changes, raw.get("tag", ""))


@dataclass(frozen=True, slots=True)
class WirePlan:
    """Everything the proxy does to the traffic of one test run.

    With `translate_back`, the test gets its own value again wherever an answer holds exactly the value that was
    sent in its place, and a later request that carries the test's own value is sent on with the new one.
    """

    edits: tuple[Edit, ...] = ()
    translate_back: bool = False
    extras: tuple[Extra, ...] = ()

    @property
    def empty(self) -> bool:
        """Whether the plan leaves every request and answer alone."""
        return not self.edits and not self.extras

    @property
    def key(self) -> str:
        """A short name that is the same for the same plan, to store a run under.

        A plan without edits translates nothing, so the switch does not count for it.
        """
        raw = self.to_dict()
        raw["translate_back"] = self.translate_back and bool(self.edits)
        return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        """Turn the plan into JSON friendly data.

        Returns:
            The plan as a dict.
        """
        return {
            "edits": [edit.to_dict() for edit in self.edits],
            "translate_back": self.translate_back,
            "extras": [extra.to_dict() for extra in self.extras],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a plan saved by `to_dict`.

        Returns:
            The plan.
        """
        return cls(
            tuple(Edit.from_dict(edit) for edit in raw.get("edits", [])),
            bool(raw.get("translate_back")),
            tuple(Extra.from_dict(extra) for extra in raw.get("extras", [])),
        )
