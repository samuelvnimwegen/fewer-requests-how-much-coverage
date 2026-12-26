"""The coverage items of every test, read from the traffic of a recording alone."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from urllib.parse import parse_qsl, urlsplit

from lesstests.coverage.traffic import FAMILIES, Family, Item, Modes, Request
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.routes import RouteShapes


class Operations:
    """Operations a test called."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the operations.

        Yields:
            An operation.
        """
        for request in requests:
            yield (request.operation,)


class Statuses:
    """Status codes per operation."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the status of every answer.

        Yields:
            An operation and status code.
        """
        for request in requests:
            yield request.operation, str(request.exchange.response.status)


class Parameters:
    """Query parameter names per operation."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the names in the query, whatever their values.

        Yields:
            An operation and parameter name.
        """
        for request in requests:
            query = urlsplit(request.exchange.request.target).query
            for name in sorted({name for name, _ in parse_qsl(query, keep_blank_values=True)}):
                yield request.operation, name


class Answers:
    """Answer body field paths per operation."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the fields that an answer held.

        Yields:
            An operation and field path.
        """
        for request in requests:
            for path, _ in request.answer_fields:
                yield request.operation, path


# These four stand in for what RESTCov reads from an API description. The other four are the tool's own families.
STAND_INS: dict[str, Family] = {
    "operation": Operations(),
    "status": Statuses(),
    "parameter": Parameters(),
    "answer": Answers(),
}


@dataclass(frozen=True, slots=True)
class ItemSet:
    """The items one test or one group of tests reaches."""

    items: frozenset[Item] = frozenset()


class TrafficItems:
    """Give every test its items, from its own requests and with no API description.

    An item starts with the name of its family, like `("status", "GET /pets/{id}", "404")`.
    """

    def __init__(self, recording: SuiteRecording) -> None:
        """Learn the route shapes from the whole recording."""
        self.recording = recording
        self.shapes = RouteShapes.learn(recording.calls)

    @cached_property
    def per_test(self) -> dict[str, ItemSet]:
        """The items of every test. The limit of `modes` counts values over the whole suite."""
        found: dict[str, set[Item]] = {}
        modes: dict[Item, set[str]] = defaultdict(set)
        for test, calls in self.recording.by_test.items():
            groups: dict[str, list[Request]] = defaultdict(list)
            for call in calls:
                groups[call.service].append(Request(call.exchange, self.shapes.operation(call)))
            found[test] = set()
            for service, requests in groups.items():
                for name, family in (STAND_INS | FAMILIES).items():
                    for item in family.items(requests):
                        if name == "modes":
                            modes[name, *item].add(test)
                        elif name == "readbacks" and service:
                            found[test].add((name, f"{service}:{item[0]}", *item[1:]))
                        else:
                            found[test].add((name, *item))
        for item in Modes.bounded(modes):
            for test in modes[item]:
                found[test].add(item)
        return {test: ItemSet(frozenset(items)) for test, items in found.items()}

    def of(self, tests: list[str]) -> ItemSet:
        """Join the items of some tests.

        Returns:
            The items any of them reaches.
        """
        return ItemSet(frozenset(item for test in tests for item in self.per_test[test].items))
