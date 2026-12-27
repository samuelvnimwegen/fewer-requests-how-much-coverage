"""The coverage items of every test, read from the traffic of a recording alone."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from lesstests.coverage.traffic import FAMILIES, Family, Item, Modes, ReadbackState, Request
from lesstests.suite.forms import SuiteRequest
from lesstests.suite.layout import SuiteRecording, SuiteSource
from lesstests.suite.openapi import OpenApiRoutes
from lesstests.suite.routes import RouteShapes
from lesstests.suite.xml_fields import XmlFields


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
        source: SuiteSource | None = None,
        checks: dict[str, frozenset[Item]] | None = None,
        openapi: OpenApiRoutes | None = None,
    ) -> None:
        """Learn the route shapes from the whole recording."""
        self.recording = recording
        calls = source if source is not None else recording.calls
        self.shapes = openapi or RouteShapes.learn(calls)
        self.counts = source.requests if source is not None else recording.requests
        self.unreadable: Counter[str] = Counter()
        self.incomplete_uploads: Counter[str] = Counter()
        self.websockets: Counter[str] = Counter()
        self.unanswered = 0
        observed = checks or {}
        found = {test: set(observed.get(test, ())) for test in self.recording.by_test}
        remaining = self.counts.copy()
        readbacks: dict[str, dict[str, ReadbackState]] = defaultdict(lambda: defaultdict(ReadbackState))
        families = STAND_INS | FAMILIES
        modes: dict[Item, set[str]] = defaultdict(set)
        del families["readbacks"]
        repeated: dict[tuple[str, str, str, int | None, bytes, bytes], tuple[str, list[Item]]] = {}
        for call in calls:
            test = call.test
            if call.status is None:
                self.unanswered += 1
            if call.incomplete_upload and recording.passed(test):
                self.incomplete_uploads[test] += 1

            # Only a WebSocket ends with this status. Its messages are not in the recording.
            if call.status == 101 and recording.passed(test):
                self.websockets[test] += 1
            key = call.service, call.method, call.target, call.status, call.request_body, call.answer_body
            short = len(call.service) + len(call.target) + len(call.request_body) + len(call.answer_body) <= 1024
            short = short and not any(call.codings)
            saved = repeated.get(key) if short else None
            operation, items = saved or (self.shapes.operation(call), [])
            requests: list[Request] = [SuiteRequest(call.open_exchange(self.unreadable), operation)]
            if saved is None:
                items = [(name, *item) for name, family in families.items() for item in family.items(requests)]
                exchange = requests[0].exchange
                for family, body in (("fields", exchange.request.body), ("answer", exchange.response.body)):
                    items.extend((family, operation, path) for path in XmlFields.read(body.data))
                if call.status is None:
                    items = [("status", operation, "no answer") if item[0] == "status" else item for item in items]
                if short and len(repeated) < 4096:
                    repeated[key] = operation, items
            for item in items:
                if item[0] == "modes":
                    modes[item].add(test)
                else:
                    found[test].add(item)
            # Even identical reads can have different earlier writes.
            for item in readbacks[test][call.service].items(requests):
                collection = f"{call.service}:{item[0]}" if call.service else item[0]
                found[test].add(("readbacks", collection, *item[1:]))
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
