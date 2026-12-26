"""The coverage items of every test, read from the traffic of a recording alone."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from lesstests.coverage.traffic import FAMILIES, Family, Item, Modes, ReadbackState, Request
from lesstests.suite.layout import SuiteFile, SuiteRecording
from lesstests.suite.openapi import OpenApiRoutes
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
            for name in sorted(
                {name for name, _ in parse_qsl(query, keep_blank_values=True, errors="surrogateescape")}
            ):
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
    """Give every test its items, from its own requests.

    An item starts with the name of its family, like `("status", "GET /pets/{id}", "404")`.
    """

    def __init__(
        self,
        recording: SuiteRecording,
        source: SuiteFile | None = None,
        checks: dict[str, frozenset[Item]] | None = None,
        openapi: OpenApiRoutes | None = None,
    ) -> None:
        """Learn the route shapes from the whole recording."""
        self.recording = recording
        calls = source if source is not None else recording.calls
        self.shapes = openapi or RouteShapes.learn(calls)
        self.counts = source.requests if source is not None else recording.requests
        observed = checks or {}
        found = {test: set(observed.get(test, ())) for test in self.recording.by_test}
        remaining = self.counts.copy()
        readbacks: dict[str, ReadbackState] = defaultdict(ReadbackState)
        families = STAND_INS | FAMILIES
        modes: dict[Item, set[str]] = defaultdict(set)
        for call in calls:
            test = call.test
            requests = [Request(call.exchange, self.shapes.operation(call))]
            # Only readbacks need earlier calls. A recording may interleave requests of different tests.
            families["readbacks"] = readbacks[test]
            for name, family in families.items():
                for item in family.items(requests):
                    if name == "modes":
                        modes[name, *item].add(test)
                    else:
                        found[test].add((name, *item))
            remaining[test] -= 1
            if not remaining[test]:
                del readbacks[test]
        for item in Modes.bounded(modes):
            for test in modes[item]:
                found[test].add(item)
        self.per_test = {test: ItemSet(frozenset(items)) for test, items in found.items()}

    def of(self, tests: list[str]) -> ItemSet:
        """Join the items of some tests.

        Returns:
            The items any of them reaches.
        """
        return ItemSet(frozenset(item for test in tests for item in self.per_test[test].items))
