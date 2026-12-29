"""The facts a test shows in its traffic, such as a status on a route. A pick keeps every fact."""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import suppress
from typing import Any, Protocol
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.etree import ElementTree

from lesstests.http_exchange import Exchange, HttpMessage, HttpRequest
from lesstests.recording import RecordedTest

type Item = tuple[str, ...]


class RouteNamer(Protocol):
    """Names the route of a request, such as `GET /pets/{id}`."""

    def route(self, request: HttpRequest) -> str:
        """Name the route."""
        ...


class LearnedRoutes:
    """Guesses which path parts are values, for an API without a description.

    A part is a value when it looks like a number, a uuid or a long token, or when the same text was sent or
    answered as a JSON value under one parent. Text under three parents or more is a word of the API. So is the
    first part, and a part right before a number or token, because `articles` in `/articles/1` can be a JSON value too.
    """

    VALUE = re.compile(
        r"-?\d+(\.\d+)?|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|(?=.*\d)(?=.*[A-Za-z])[\w-]{10,}", re.IGNORECASE
    )

    def __init__(self, exchanges: Iterable[Exchange]) -> None:
        """Collect the texts that were JSON values and the parents of every path part."""
        parents: dict[str, set[str]] = defaultdict(set)
        values: set[str] = set()
        words: set[str] = set()
        for exchange in exchanges:
            path = self._path(exchange.request)
            for number, part in enumerate(path):
                parents[part].add("/".join(path[:number]))
                if self.VALUE.fullmatch(part):
                    words.update(path[number - 1 : number])
            words.add(path[0])
            for body in (exchange.request.json, exchange.response.json):
                values |= {value for _, value in JsonFields.leaves(body) if isinstance(value, str) and len(value) > 2}
        self._names = {part for part in values.intersection(parents) - words if len(parents[part]) < 3}

    @staticmethod
    def _path(request: HttpRequest) -> list[str]:
        return [unquote(part) for part in urlsplit(request.target).path.strip("/").split("/")]

    def route(self, request: HttpRequest) -> str:
        """Put `{}` in place of every value.

        Returns:
            The method and the path shape.
        """
        parts = ("{}" if self.VALUE.fullmatch(p) or p in self._names else p for p in self._path(request))
        return f"{request.method} /{'/'.join(parts)}"


class JsonFields:
    """Walks a JSON value."""

    @staticmethod
    def leaves(value: Any) -> Iterator[tuple[str, Any]]:
        """Read every leaf, with all entries of a list under one path.

        Yields:
            The path, like `.pets[].name`, and the value.
        """
        # A stack in place of recursion, so a deeply nested body cannot hit the recursion limit.
        stack = [("", value)]
        while stack:
            path, value = stack.pop()
            if isinstance(value, dict) and value:
                stack += [(f"{path}.{key}", child) for key, child in value.items()]
            elif isinstance(value, list) and value:
                path += "[]"
                stack += [(path, child) for child in value]
            elif path:
                yield path, value


class BodyFields:
    """Reads the fields of a JSON, form, upload or XML body."""

    UPLOAD = re.compile(rb'form-data;[^\r\n]*?\bname="([^"\r\n]*)"', re.IGNORECASE)

    @classmethod
    def read(cls, message: HttpMessage) -> list[tuple[str, Any]]:
        """Read every field with its value. An upload shows only its names.

        Returns:
            The path and the value of each field.
        """
        # Some clients, like curl and urllib, call every body a form, so JSON goes first.
        if (value := message.json) is not None:
            return list(JsonFields.leaves(value))
        kind = message.header("Content-Type").lower()
        if "x-www-form-urlencoded" in kind:
            return parse_qsl(message.plain.decode(errors="replace"), keep_blank_values=True)
        if "multipart/form-data" in kind:
            return [(name.decode(errors="replace"), None) for name in cls.UPLOAD.findall(message.body)]
        if "xml" in kind:
            with suppress(ElementTree.ParseError):
                return list(cls.xml(ElementTree.fromstring(message.plain)))
        return []

    @classmethod
    def xml(cls, node: ElementTree.Element, above: str = "") -> Iterator[tuple[str, str]]:
        """Walk the attributes and elements below a node.

        Yields:
            The path, like `tags.tag.name` or `tags.@id`, and the text.
        """
        yield from ((f"{above}@{name}", value) for name, value in node.items())
        for child in node:
            yield above + child.tag, child.text or ""
            yield from cls.xml(child, f"{above}{child.tag}.")


class TrafficItems:
    """Reads the items of every test from its own requests."""

    # A field with one of these names picks a mode of the API, so its values count and not only its name.
    MODE = re.compile(
        r"(type|method|mode|strategy|rule|status|state|sort|order|enabled|command)(\[\])*$", re.IGNORECASE
    )

    def __init__(self, tests: Iterable[RecordedTest], routes: RouteNamer | None = None) -> None:
        """Learn the routes from all traffic unless a namer is given."""
        self._tests = list(tests)
        self._routes = routes or LearnedRoutes(exchange for test in self._tests for exchange in test.exchanges)

    def per_test(self) -> dict[str, frozenset[Item]]:
        """Collect the items of every test.

        Returns:
            The items by test name.
        """
        found = {test.name: {item for ex in test.exchanges for item in self._items(ex)} for test in self._tests}
        values: dict[Item, set[Item]] = defaultdict(set)
        for item in set().union(*found.values()):
            if item[0] == "mode":
                values[item[:-1]].add(item)

        # One value says nothing about modes and more than twelve look like free text.
        free = {item for group in values.values() if not 2 <= len(group) <= 12 for item in group}
        return {name: frozenset(items - free) for name, items in found.items()}

    def _items(self, exchange: Exchange) -> Iterator[Item]:
        request, response = exchange.request, exchange.response
        route = self._routes.route(request)
        yield "route", route
        yield "status", route, str(response.status)
        for message in (request, response):
            if kind := message.header("Content-Type").partition(";")[0].strip().lower():
                yield "content type", route, type(message).__name__, kind
        query = parse_qsl(urlsplit(request.target).query, keep_blank_values=True)
        yield from (("parameter", route, name) for name, _ in query)
        yield from (("answer", route, str(response.status), path) for path in dict(BodyFields.read(response)))
        fields = BodyFields.read(request)
        yield from (("field", route, path) for path, _ in fields)
        for path, value in [*query, *fields]:
            if isinstance(value, bool) or (isinstance(value, (str, int)) and self.MODE.search(path)):
                yield "mode", route, path, str(value)
