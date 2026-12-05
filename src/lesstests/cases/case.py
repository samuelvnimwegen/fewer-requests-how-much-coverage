"""One request case and the request view it is built from."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from lesstests.coverage.traffic import Request
from lesstests.http.exchange import Exchange


@dataclass(frozen=True, slots=True)
class Origin:
    """Where a value came from. It stands in for a literal that does not matter."""

    kind: str
    detail: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        """The origin in angle brackets. A JSON literal never starts with `<`, so the two never meet."""
        words = " ".join((self.kind, *self.detail))
        return "<" + words.replace("\n", "\\n").replace("\r", "\\r") + ">"


@dataclass(slots=True)
class SentRequest:
    """One recorded exchange, read the way the case rule needs it."""

    test: str
    number: int
    exchange: Exchange

    @property
    def method(self) -> str:
        """The HTTP method."""
        return self.exchange.request.method

    @property
    def parts(self) -> tuple[str, ...]:
        """The path segments, decoded."""
        path = urlsplit(self.exchange.request.target).path
        return tuple(unquote(part) for part in path.split("/") if part)

    @property
    def query(self) -> list[tuple[str, str]]:
        """The query arguments in the order they were sent."""
        return parse_qsl(urlsplit(self.exchange.request.target).query, keep_blank_values=True)

    @property
    def command(self) -> str | None:
        """The first `command` query argument, which picks what an operation does."""
        return next((value for key, value in self.query if key == "command"), None)

    @property
    def status(self) -> int:
        """The status of the answer."""
        return self.exchange.response.status

    @property
    def body(self) -> Any:
        """The JSON body of the request, or None."""
        request = self.exchange.request
        return Request.body(request.body, request.headers)

    @property
    def answer(self) -> Any:
        """The JSON body of the answer, or None."""
        response = self.exchange.response
        return Request.body(response.body, response.headers)

    @property
    def user(self) -> str | None:
        """The `Authorization` header, which says who sent the request."""
        return self.exchange.request.headers.get("Authorization")

    @property
    def when(self) -> datetime | None:
        """The `Date` header of the answer, or None."""
        try:
            return parsedate_to_datetime(self.exchange.response.headers.get("Date") or "")
        except (TypeError, ValueError):
            return None

    def fields(self) -> Iterator[tuple[str, Any]]:
        """Read the body leaves and the query arguments in a fixed order.

        Yields:
            A field path and its value. Array positions stay in the path.
        """
        data = self.exchange.request.body.data
        body = self.body
        if body is not None:
            yield from self._leaves(body, "")
        elif data:
            yield "$body", "sha256:" + sha256(data).hexdigest()
        commands = [value for key, value in self.query if key == "command"]
        for index, value in enumerate(commands[1:], 1):
            yield f"?command[{index}]", value
        for key in sorted({key for key, _ in self.query if key != "command"}):
            values = [value for name, value in self.query if name == key]
            if len(values) == 1:
                yield "?" + key, values[0]
            else:
                yield from ((f"?{key}[{index}]", value) for index, value in enumerate(values))

    @classmethod
    def _leaves(cls, node: Any, path: str) -> Iterator[tuple[str, Any]]:
        """Walk nested JSON. Empty containers are leaves too.

        Yields:
            A field path and its value.
        """
        if isinstance(node, dict) and node:
            for name in sorted(node):
                key = name if name.isidentifier() else f"[{json.dumps(name, ensure_ascii=False)}]"
                joined = path + ("." if path and name.isidentifier() else "") + key
                yield from cls._leaves(node[name], joined)
        elif isinstance(node, list) and node:
            for index, value in enumerate(node):
                yield from cls._leaves(value, f"{path}[{index}]")
        else:
            yield path or "$", node


@dataclass(slots=True)
class Inputs:
    """What a case keeps of one request: its route and its fields, with the origins that are known."""

    route: tuple[str, ...]
    fields: list[tuple[str, Any]]
    origins: dict[str, Origin] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Case:
    """A request by operation, command, status and inputs. Each input is a JSON literal or an origin."""

    method: str
    route: tuple[str, ...]
    command: str | None
    status: int
    fields: tuple[tuple[str, str], ...]

    @classmethod
    def of(cls, sent: SentRequest, inputs: Inputs) -> "Case":
        """Turn the inputs into texts. Equal JSON numbers such as `100` and `100.0` give the same text.

        Returns:
            The case.
        """
        texts = []
        for path, value in inputs.fields:
            origin = inputs.origins.get(path)
            if type(value) is float and value.is_integer():
                value = int(value)
            literal = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            texts.append((path, origin.text if origin else literal))
        return cls(sent.method, inputs.route, sent.command, sent.status, tuple(texts))

    @property
    def heading(self) -> str:
        """The operation, command and status on one line."""
        route = "/" + "/".join(quote(part, safe="{}:._~-") for part in self.route)
        command = f" command={json.dumps(self.command)}" if self.command is not None else ""
        return f"{self.method} {route}{command} -> {self.status}"

    @property
    def line(self) -> str:
        """The heading and every input on one line."""
        return f"{self.heading} {' '.join(f'{path}={text}' for path, text in self.fields)}".rstrip()

    def changes(self, other: "Case") -> list[tuple[str, str | None, str | None]]:
        """Compare the inputs of two cases.

        Returns:
            Each field that differs, with its text here and in the other case, or None when absent.
        """
        mine, theirs = dict(self.fields), dict(other.fields)
        return [
            (path, mine.get(path), theirs.get(path))
            for path in sorted(mine.keys() | theirs.keys())
            if mine.get(path) != theirs.get(path)
        ]
