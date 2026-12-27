"""One request case and the request view it is built from."""

import gzip
import json
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from email.utils import mktime_tz, parsedate_tz
from hashlib import sha256
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from lesstests.api_traffic.request_response import Body, Exchange, Headers


@dataclass(frozen=True, slots=True)
class Origin:
    """Where a value came from. It stands in for a literal that does not matter."""

    kind: str
    detail: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        """The origin in angle brackets, for printing only."""
        words = " ".join((self.kind, *self.detail))
        return "<" + words.replace("\n", "\\n").replace("\r", "\\r") + ">"


class Json:
    """Reads JSON with exact numbers and writes every value in one canonical form."""

    NOT_JSON = object()

    @classmethod
    def read(cls, body: Body, headers: Headers) -> Any:
        """Decode a recorded body. A gzip body stays compressed in the recording.

        Returns:
            The value, with numbers as `int` or `Decimal`, or `NOT_JSON`.
        """
        data = body.data
        try:
            if "gzip" in (headers.get("Content-Encoding") or "").lower():
                data = gzip.decompress(data)
            return json.loads(data, parse_float=Decimal, parse_int=Decimal)
        except (ValueError, OSError, EOFError, zlib.error, RecursionError):
            return cls.NOT_JSON

    @staticmethod
    def number(value: int | float | Decimal) -> str | None:
        """Write a number from its digits and exponent, without rounding, so equal numbers give equal text.

        Returns:
            The text, like `100`, `0.5` or `12e40`, or None for a value that is no finite number.
        """
        number = value if isinstance(value, Decimal) else Decimal(repr(value) if type(value) is float else value)
        if not number.is_finite():
            return None
        sign, numerals, exponent = number.as_tuple()
        digits = "".join(map(str, numerals)).lstrip("0")
        if not digits:
            return "0"
        kept = digits.rstrip("0")
        exponent = int(exponent) + len(digits) - len(kept)
        sign_text = "-" if sign else ""
        if 0 <= exponent <= 20:
            return sign_text + kept + "0" * exponent
        if -40 <= exponent < 0:
            padded = kept.rjust(1 - exponent, "0")
            return f"{sign_text}{padded[:exponent]}.{padded[exponent:]}"
        return f"{sign_text}{kept}e{exponent}"

    @classmethod
    def text(cls, value: Any) -> str:
        """Write a leaf value.

        Returns:
            The canonical text. A string stays a quoted JSON string.
        """
        number = cls.number(value) if isinstance(value, int | float | Decimal) and not isinstance(value, bool) else None
        if number is not None:
            return number
        return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(slots=True)
class SentRequest:
    """One recorded exchange, read the way the case rule needs it."""

    test: str
    number: int
    exchange: Exchange

    # Query names with other characters are quoted, so `tag[0]` and a repeated `tag` never meet.
    PLAIN_NAME = re.compile(r"[A-Za-z0-9_.-]+")

    @property
    def method(self) -> str:
        """The HTTP method."""
        return self.exchange.request.method

    @property
    def parts(self) -> tuple[str, ...]:
        """The path split at each `/` as sent, still percent encoded. `/a` gives `("", "a")` and `*` gives `("*",)`."""
        return tuple(self.exchange.request.target.split("?", 1)[0].split("#", 1)[0].split("/"))

    @property
    def query(self) -> list[tuple[str, str]]:
        """The query arguments in the order they were sent, with bytes that are no UTF-8 kept apart."""
        query = urlsplit(self.exchange.request.target).query
        return parse_qsl(query, keep_blank_values=True, errors="surrogateescape")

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
        """The JSON body of the request, or `Json.NOT_JSON`."""
        return Json.read(self.exchange.request.body, self.exchange.request.headers)

    @property
    def answer(self) -> Any:
        """The JSON body of the answer, or `Json.NOT_JSON`."""
        return Json.read(self.exchange.response.body, self.exchange.response.headers)

    @property
    def user(self) -> str | None:
        """The `Authorization` header, which says who sent the request."""
        return self.exchange.request.headers.get("Authorization")

    @property
    def when(self) -> int | None:
        """The `Date` header of the answer as seconds since 1970, or None."""
        try:
            parsed = parsedate_tz(self.exchange.response.headers.get("Date") or "")
            return mktime_tz(parsed) if parsed else None
        except (ValueError, OverflowError):
            return None

    @staticmethod
    def segment(part: str) -> str:
        """Decode one path segment.

        Returns:
            The text, with bytes that are no UTF-8 kept apart.
        """
        return unquote(part, errors="surrogateescape")

    def fields(self) -> Iterator[tuple[str, str | None, Any]]:
        """Read the body leaves and the query arguments in a fixed order.

        Yields:
            A field path, the name of the key that holds the value, and the value. Array positions stay in the path.
        """
        data = self.exchange.request.body.data
        body = self.body
        if body is not Json.NOT_JSON:
            yield from self._leaves(body, "", None)
        elif data:
            yield "$body", None, "sha256:" + sha256(data).hexdigest()
        names: dict[str, int] = {}
        for key, _ in self.query:
            names[key] = names.get(key, 0) + 1
        seen: dict[str, int] = {}
        rows = []
        for key, value in self.query:
            index = seen.get(key, 0)
            seen[key] = index + 1
            if key == "command" and index == 0:
                continue
            name = key if self.PLAIN_NAME.fullmatch(key) else json.dumps(key)
            path = f"?{name}#{index}" if names[key] > 1 else f"?{name}"
            rows.append((path, key, value))
        yield from sorted(rows, key=lambda row: (row[1], row[0]))

    @classmethod
    def _leaves(cls, node: Any, path: str, name: str | None) -> Iterator[tuple[str, str | None, Any]]:
        """Walk nested JSON in key and array order with a stack, so deep nesting can't hit the recursion limit.

        Yields:
            A field path, the name of the key that holds the value, and the value. Empty containers are leaves too.
        """
        stack = [(node, path, name)]
        while stack:
            node, path, name = stack.pop()
            if isinstance(node, dict) and node:
                children = []
                for key in sorted(node):
                    shown = key if key.isidentifier() else f"[{json.dumps(key)}]"
                    children.append((node[key], path + ("." if path and key.isidentifier() else "") + shown, key))
                stack.extend(reversed(children))
            elif isinstance(node, list) and node:
                stack.extend(reversed([(value, f"{path}[{index}]", name) for index, value in enumerate(node)]))
            else:
                yield path or "$", name, node


type Input = str | Origin


@dataclass(slots=True)
class Inputs:
    """What a case keeps of one request: its route and its fields, with the origins that are known."""

    route: tuple[str, ...]
    fields: list[tuple[str, Any]]
    origins: dict[str, Origin] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Case:
    """A request by operation, command, status and inputs. Each input is a canonical JSON literal or an origin."""

    method: str
    route: tuple[str, ...]
    command: str | None
    status: int
    fields: tuple[tuple[str, Input], ...]

    @classmethod
    def of(cls, sent: SentRequest, inputs: Inputs) -> "Case":
        """Turn the inputs into canonical texts. Equal numbers such as `100` and `100.0` give the same text.

        Returns:
            The case.
        """
        values = tuple((path, inputs.origins.get(path) or Json.text(value)) for path, value in inputs.fields)
        return cls(sent.method, inputs.route, sent.command, sent.status, values)

    @staticmethod
    def shown(value: Input | None) -> str:
        """Print one input.

        Returns:
            The literal, the origin in angle brackets, or `<absent>`.
        """
        if value is None:
            return "<absent>"
        return value.text if isinstance(value, Origin) else value

    @property
    def heading(self) -> str:
        """The operation, command and status on one line."""
        route = "/".join(self.route)
        command = f" command={json.dumps(self.command)}" if self.command is not None else ""
        return f"{self.method} {json.dumps(route)[1:-1]}{command} -> {self.status}"

    @property
    def line(self) -> str:
        """The heading and every input on one line."""
        inputs = " ".join(f"{path}={self.shown(value)}" for path, value in self.fields)
        return f"{self.heading} {inputs}".rstrip()

    def changes(self, other: "Case") -> list[tuple[str, str, str]]:
        """Compare the inputs of two cases.

        Returns:
            Each field that differs, with its printed value here and in the other case.
        """
        mine, theirs = dict(self.fields), dict(other.fields)
        return [
            (path, self.shown(mine.get(path)), self.shown(theirs.get(path)))
            for path in sorted(mine.keys() | theirs.keys())
            if mine.get(path) != theirs.get(path)
        ]
