"""Names the route of a request, with or without an API description."""

import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Protocol
from urllib.parse import unquote, urlsplit

from lesstests.traffic.body_fields import JsonFields
from lesstests.traffic.http_exchange import Exchange, HttpRequest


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
