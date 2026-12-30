"""The facts a test shows in its traffic, such as a status on a route. A pick keeps every fact."""

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from urllib.parse import parse_qsl, urlsplit

from lesstests.items.item import Item
from lesstests.items.routes import LearnedRoutes, RouteNamer
from lesstests.traffic.body_fields import BodyFields
from lesstests.traffic.http_exchange import Exchange
from lesstests.traffic.recording import RecordedTest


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
        yield from (("answer", route, str(response.status), path) for path, _ in BodyFields.read(response))
        fields = BodyFields.read(request)
        yield from (("field", route, path) for path, _ in fields)
        for path, value in [*query, *fields]:
            if isinstance(value, bool) or (isinstance(value, (str, int)) and self.MODE.search(path)):
                yield "mode", route, path, str(value)
