"""Read the behaviours a test shows in its recorded HTTP traffic."""

import gzip
import json
import re
import zlib
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import cached_property
from pathlib import Path
from typing import Any, Protocol, Self
from urllib.parse import parse_qs, parse_qsl, unquote, urlsplit

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers
from lesstests.coverage.failures import Failure, Mask
from lesstests.coverage.restcov import CoverageSet, Criterion
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest

type Item = tuple[str, ...]


class Request:
    """One recorded exchange with its operation and lazily decoded request fields."""

    _escape = str.maketrans({char: "\\" + char for char in ".[]\\"})

    def __init__(self, exchange: Exchange, operation: str) -> None:
        """Keep the exchange and its operation name."""
        self.exchange = exchange
        self.operation = operation

        # The check that failed after this answer. Only the last request of a red test has one.
        self.failure: Failure | None = None

    @staticmethod
    def body(body: Body, headers: Headers) -> Any:
        """Read a recorded JSON body. The recording keeps a gzip body compressed.

        Returns:
            The decoded value or None for an absent, invalid or too deeply nested body.
        """
        data = body.data
        try:
            if "gzip" in (headers.get("Content-Encoding") or "").lower():
                data = gzip.decompress(data)
            return json.loads(data, parse_float=Decimal) if data else None
        except (ValueError, InvalidOperation, OSError, EOFError, zlib.error, RecursionError):
            return None

    @cached_property
    def request_json(self) -> Any:
        """The request value shared by field and readback coverage."""
        request = self.exchange.request
        return self.body(request.body, request.headers)

    @cached_property
    def answer_json(self) -> Any:
        """The answer value shared by field and readback coverage."""
        response = self.exchange.response
        return self.body(response.body, response.headers)

    @cached_property
    def fields(self) -> list[tuple[str, Any]]:
        """Read leaf values with array positions folded.

        Returns:
            The field paths and their values.
        """
        return list(self._leaves(self.request_json, ""))

    @cached_property
    def answer_fields(self) -> list[tuple[str, Any]]:
        """Read the leaf values of the answer the same way.

        Returns:
            The field paths and their values.
        """
        return list(self._leaves(self.answer_json, ""))

    @cached_property
    def sent(self) -> set[str]:
        """Read the values the test chose for this request, as text.

        Returns:
            The path values, query values and JSON body values.
        """
        url = urlsplit(self.exchange.request.target)
        template = self.operation.partition(" ")[2].split("/")

        # The recorded path can start with a server prefix, so the two are lined up from the end.
        pairs = zip(reversed(url.path.rstrip("/").split("/")), reversed(template), strict=False)
        path = {unquote(part) for part, name in pairs if name.startswith("{")}
        query = {value for _, value in parse_qsl(url.query)}
        # Keep the existing spelling of decimal values when masking a failed check.
        body = {
            value if isinstance(value, str) else json.dumps(value, default=float)
            for _, value in self.fields
            if isinstance(value, (str, int, float, Decimal)) and not isinstance(value, bool)
        }
        return path | query | body

    @classmethod
    def _leaves(cls, value: Any, path: str) -> Iterator[tuple[str, Any]]:
        """Walk nonempty containers and keep empty containers as leaves.

        Yields:
            A field path and its recorded value.
        """
        # A stack in place of recursion, so a deeply nested body cannot hit the recursion limit.
        stack = [(value, path)]
        while stack:
            value, path = stack.pop()
            if isinstance(value, dict) and value:
                # Escape path separators inside a key so literal dots cannot look like nested fields.
                stack.extend((child, path + "." + key.translate(cls._escape)) for key, child in reversed(value.items()))
            elif isinstance(value, list) and value:
                stack.extend((child, path + "[]") for child in reversed(value))
            elif path:
                yield path, value


class Family(Protocol):
    """Collect one kind of behaviour within a test."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the test in recording order.

        Yields:
            Items witnessed by the test.
        """
        ...


class Commands:
    """Dispatch values sent in the command query parameter."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read dispatch values.

        Yields:
            An operation and command value.
        """
        for request in requests:
            query = urlsplit(request.exchange.request.target).query
            for value in parse_qs(query, errors="surrogateescape").get("command", []):
                yield request.operation, value


class Fields:
    """Request body field paths per operation."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the fields that a request sent.

        Yields:
            An operation and field path.
        """
        for request in requests:
            for path, _ in request.fields:
                yield request.operation, path


class Modes:
    """Boolean switches and short sets of named choices."""

    suffix = re.compile(r"(type|method|strategy(code)?|rule|frequency|calculation|enabled)(\[\])*$", re.I)

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read possible mode values before applying the suite wide limit.

        Yields:
            An operation, field path and typed JSON value.
        """
        for request in requests:
            for path, value in request.fields:
                if (
                    (isinstance(value, bool) or self.suffix.search(path))
                    and isinstance(value, (int, bool, str))
                    and len(str(value)) < 64
                ):
                    yield request.operation, path, json.dumps(value)

    @staticmethod
    def bounded(items: Iterable[Item]) -> set[Item]:
        """Keep fields with two through twelve different values across the full suite.

        Returns:
            The accepted mode items.
        """
        values: dict[Item, set[Item]] = defaultdict(set)
        for item in items:
            values[item[:-1]].add(item)
        return {item for group in values.values() if 2 <= len(group) <= 12 for item in group}


class Readbacks:
    """Fields written on creation and returned by a later read of that resource."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Follow integer resourceId values returned by successful creates in this test.

        Yields:
            A collection path and top level field read back with its original scalar value.
        """
        yield from ReadbackState().items(requests)


class ReadbackState:
    """The creates that a later request of this test could read back."""

    def __init__(self) -> None:
        """Start a test without any writes."""
        self.pending: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.seen: set[tuple[str, str, str]] = set()

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Continue the same test across batches of requests.

        Yields:
            Fields read back after a create.
        """
        pending, seen = self.pending, self.seen
        for request in requests:
            req, res = request.exchange.request, request.exchange.response
            url = urlsplit(req.target)
            path = url.path.rstrip("/")

            # The recorder keeps the path only, so the host has to come from its header.
            host = url.netloc or req.headers.get("Host") or ""
            location = (url.scheme, host, path)
            parent, _, tail = path.rpartition("/")
            if not 200 <= res.status < 300:
                continue
            if req.method in {"PUT", "PATCH", "DELETE"} or (req.method == "POST" and tail.isdigit()):
                pending.pop(location, None)
            if req.method == "POST" and not tail.isdigit():
                created = request.answer_json
                resource = created.get("resourceId") if isinstance(created, dict) else None
                if type(resource) is int:
                    target = (url.scheme, host, f"{path}/{resource}")
                    written = request.request_json

                    # Repeated create identifiers make the source of a later value ambiguous.
                    if target not in seen and isinstance(written, dict):
                        pending[target] = written
                    else:
                        pending.pop(target, None)
                    seen.add(target)
            if req.method == "GET" and location in pending:
                returned = request.answer_json
                if isinstance(returned, dict):
                    collection = "/".join("{}" if part.isdigit() else part for part in parent.split("/"))
                    for key, value in pending[location].items():
                        if (
                            type(value) in {int, bool, float, str, Decimal}
                            and type(returned.get(key)) is type(value)
                            and returned[key] == value
                        ):
                            yield collection, key


class Disagreements:
    """Failed checks of red tests. Tests that fail the same check on the same operation share one item."""

    def items(self, requests: list[Request]) -> Iterator[Item]:
        """Read the failed check, with ids and the values the test sent masked.

        Yields:
            An operation, the expected value and the found value.
        """
        if not any(request.failure is not None for request in requests):
            return
        mask = Mask(value for request in requests for value in request.sent)
        for request in requests:
            if request.failure is not None:
                expected, found = request.failure.check
                yield request.operation, mask.apply(expected), mask.apply(found)


FAMILIES: dict[str, Family] = {
    "commands": Commands(),
    "modes": Modes(),
    "fields": Fields(),
    "readbacks": Readbacks(),
    "disagreements": Disagreements(),
}


@dataclass(slots=True)
class TrafficCoverage:
    """Distinct items and the tests that witness each one."""

    witnesses: dict[str, dict[Item, set[JavaTest]]]

    @classmethod
    def of(cls, recording: Recording, full: CoverageSet, names: tuple[str, ...]) -> Self:
        """Collect the families of a recording, with the failed checks its reports hold.

        Returns:
            The witnesses of each enabled family.
        """
        meta = recording.meta()
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        return cls.collect(recording.records_for_coverage(), api, full, names, recording.failures())

    @classmethod
    def collect(
        cls,
        records: list[RecordedTest],
        api: ApiDescription,
        full: CoverageSet,
        names: tuple[str, ...],
        failures: Mapping[JavaTest, Failure] | None = None,
    ) -> Self:
        """Match requests to observed RESTCov paths with literal paths tried first.

        A path that some operation of the request's own method covers wins over a path of another method.
        `failures` holds the failed check of each red test, which the `disagreements` family reads.

        Returns:
            The witnesses of each enabled family.
        """
        if not names:
            return cls({})
        paths = sorted((i.key for i in full.items if i.criterion == Criterion.PATH), key=lambda p: (p.count("{"), p))
        patterns = [(re.compile(re.sub(r"\\\{[^}]+\\\}", "[^/]+", re.escape(path))), path) for path in paths]
        operations = {
            (method.upper(), path)
            for method, _, path in (i.key.partition(" ") for i in full.items if i.criterion == Criterion.OPERATION)
        }
        matched: dict[tuple[str, str], str] = {}
        witnesses: dict[str, dict[Item, set[JavaTest]]] = {name: defaultdict(set) for name in names}
        for record in records:
            requests = []
            for exchange in record.exchanges:
                method = exchange.request.method
                path = api.path_of(exchange.request.target).rstrip("/") or "/"
                if (method, path) not in matched:
                    fitting = [p for pattern, p in patterns if pattern.fullmatch(path)]
                    own = [p for p in fitting if (method.upper(), p) in operations]
                    matched[method, path] = next(iter(own or fitting), "<unmatched>")
                requests.append(Request(exchange, f"{method} {matched[method, path]}"))

            # A failed check stops the test, so it is about the last answer the test got.
            failure = failures.get(record.test) if failures else None
            if requests and failure is not None:
                requests[-1].failure = failure.without_name_of(record.test)
            for name in names:
                for item in FAMILIES[name].items(requests):
                    witnesses[name][item].add(record.test)
        if "modes" in witnesses:
            modes = witnesses["modes"]
            witnesses["modes"] = {item: modes[item] for item in Modes.bounded(modes)}
        return cls(witnesses)

    def within(self, tests: Iterable[JavaTest]) -> Self:
        """Leave out every test outside a pool, and every item no test of the pool shows.

        Returns:
            The witnesses inside the pool.
        """
        pool = set(tests)
        return type(self)(
            {
                name: {item: group & pool for item, group in items.items() if group & pool}
                for name, items in self.witnesses.items()
            }
        )

    def counts(self, tests: list[JavaTest]) -> dict[str, int]:
        """Count distinct covered items in each enabled family.

        Returns:
            Item counts by family.
        """
        selected = set(tests)
        return {
            name: sum(not selected.isdisjoint(group) for group in items.values())
            for name, items in self.witnesses.items()
        }
