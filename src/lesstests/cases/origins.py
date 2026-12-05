"""Where the values of a request came from."""

from decimal import Decimal
from typing import Any, Protocol

from lesstests.cases.case import Inputs, Json, Origin, SentRequest


class Origins(Protocol):
    """Reads one recording in run order and says which values the run made. A subject can bring its own."""

    def inputs(self, sent: SentRequest) -> Inputs:
        """Describe one request before its answer is learned.

        Returns:
            The route, the fields and the origins this class knows.
        """
        ...

    def learn(self, sent: SentRequest) -> None:
        """Remember what the answer of this request issued."""
        ...


class RunIds:
    """Knows only what holds for any API: an id an earlier answer issued is made by the run.

    The id must sit under a key named `id` or ending in `Id`, `ID` or `_id`, in a successful answer. A later request
    that sends it as a path segment or under such a key gets an origin. Every other value stays as sent.
    """

    def __init__(self) -> None:
        """Start with no issued id."""
        self.issued: set[str] = set()

    @staticmethod
    def names_id(key: str | None) -> bool:
        """Check whether a field name says the field holds an id.

        Returns:
            True for `id` and names that end in `Id`, `ID` or `_id`.
        """
        return key is not None and (key.lower() == "id" or key.endswith(("Id", "ID", "_id")))

    @staticmethod
    def as_id(value: Any) -> str | None:
        """Read a value that can be an id.

        Returns:
            The value as canonical text, or None for anything but a whole number or a non empty string.
        """
        if type(value) is str:
            return value or None
        if isinstance(value, bool):
            return None
        text = Json.number(value) if isinstance(value, int | Decimal) else None
        return text if text is not None and "." not in text and "e-" not in text else None

    def inputs(self, sent: SentRequest) -> Inputs:
        """Put `{id}` in the route for each issued id and mark the id fields the run made.

        The ids of one request are numbered, so a request that sends the same id twice stays apart from one that
        sends two ids.

        Returns:
            The inputs.
        """
        route, fields, origins = [], [], {}
        numbers: dict[str, int] = {}

        def origin(value: str) -> Origin:
            number = numbers.setdefault(value, len(numbers) + 1)
            return Origin("id", (str(number), "from the run"))

        for index, part in enumerate(sent.parts):
            decoded = SentRequest.segment(part)
            if decoded in self.issued:
                slot = f"@{index}"
                fields.append((slot, part))
                origins[slot] = origin(decoded)
                part = "{id}"
            route.append(part)
        for path, key, value in sent.fields():
            fields.append((path, value))
            if self.names_id(key) and (text := self.as_id(value)) in self.issued:
                origins[path] = origin(text)
        return Inputs(tuple(route), fields, origins)

    def learn(self, sent: SentRequest) -> None:
        """Remember every id in a successful answer."""
        if 200 <= sent.status < 300:
            self._walk(sent.answer)

    def _walk(self, node: Any) -> None:
        """Collect ids at any depth."""
        stack = [node]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                for key, value in node.items():
                    if self.names_id(key) and (text := self.as_id(value)) is not None:
                        self.issued.add(text)
                    stack.append(value)
