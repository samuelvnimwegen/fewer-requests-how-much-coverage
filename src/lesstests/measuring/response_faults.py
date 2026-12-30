"""Plants one wrong answer at a time between the API and the tests."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import Any

from lesstests.items.routes import LearnedRoutes
from lesstests.traffic.http_exchange import Exchange, HttpResponse


@dataclass(frozen=True, slots=True)
class ResponseFault:
    """One edit at one field of a route and status. None in a path matches every list entry."""

    route: str
    status: int
    kind: str = "wrong status"
    path: tuple[str | None, ...] = ()

    def edits(self, parent: Any, key: str | int) -> Iterator[tuple["ResponseFault", Any, str | int, Any]]:
        """Find the possible edits in this part of an answer.

        Yields:
            A fault, the container, the key and the replacement. None removes a field.
        """
        value = parent[key]
        if isinstance(key, str):
            yield replace(self, kind="missing field"), parent, key, None
        if isinstance(value, dict):
            for name in value:
                yield from replace(self, path=(*self.path, name)).edits(value, name)
        elif isinstance(value, list) and value:
            yield replace(self, kind="empty list"), parent, key, []
            entry = replace(self, path=(*self.path, None))
            for index in range(len(value)):
                yield from entry.edits(value, index)
        elif isinstance(value, bool):
            yield replace(self, kind="wrong value"), parent, key, not value
        elif isinstance(value, str | int | float):
            identifier = isinstance(key, str) and (key.lower() == "id" or key.endswith("Id"))
            if identifier and isinstance(value, str | int):
                changed = self._wrong_id(value) if isinstance(value, str) else value + 1
                yield replace(self, kind="wrong id"), parent, key, changed
            elif isinstance(value, str):
                changed = "other" if value == "changed" else "changed"
                yield replace(self, kind="wrong value"), parent, key, changed
            elif value + 1 != value:
                yield replace(self, kind="wrong value"), parent, key, value + 1

    @staticmethod
    def _wrong_id(value: str) -> str:
        """Change the last letter or digit.

        Returns:
            A different id with the same shape when possible.
        """
        if not (match := re.search("[0-9a-zA-Z]", value[::-1])):
            return value + "1"
        index = len(value) - match.start() - 1
        char = value[index]
        pair = "01" if char.isdigit() else "AB" if char.isupper() else "ab"
        return value[:index] + (pair[1] if char == pair[0] else pair[0]) + value[index + 1 :]

    def change(self, routes: LearnedRoutes, exchange: Exchange) -> HttpResponse:
        """Plant this fault in every matching answer.

        Returns:
            The edited answer or the original when nothing matched.
        """
        answer = exchange.response
        if self.status != answer.status or self.route != routes.route(exchange.request):
            return answer
        if self.kind == "wrong status":
            status = HTTPStatus.BAD_REQUEST if 200 <= answer.status < 300 else HTTPStatus.OK
            return replace(answer, status=status.value, reason=status.phrase)
        root = [answer.json]
        edits = ResponseFault(self.route, self.status).edits(root, 0)
        matches = [(parent, key, value) for fault, parent, key, value in edits if fault == self]
        if not matches:
            return answer
        for parent, key, value in matches:
            if value is None:
                del parent[key]
            else:
                parent[key] = value
        headers = tuple(h for h in answer.headers if h[0].lower() not in ("content-encoding", "content-length"))
        return replace(answer, headers=headers, body=json.dumps(root[0]).encode())
