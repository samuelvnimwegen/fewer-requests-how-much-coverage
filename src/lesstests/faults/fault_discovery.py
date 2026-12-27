"""Find possible edits in each response and record which tests receive them."""

import gzip
import json
import re
import zlib
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self
from urllib.parse import parse_qs, urlsplit

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpResponse
from lesstests.faults.fault_types import (
    BodyChange,
    Edit,
    EmptyList,
    FaultFamily,
    Location,
    MissingField,
    WrongId,
    WrongValue,
)
from lesstests.privacy import write_private

if TYPE_CHECKING:
    from lesstests.record.recorded_test import RecordedTest
    from lesstests.record.recording_storage import Recording


@dataclass(slots=True)
class JsonDocument:
    """The original text and its values in document order."""

    text: str
    encoding: str
    locations: list[Location]

    @staticmethod
    def _number(token: str) -> float:
        """Read a JSON decimal.

        Returns:
            A number that survives JSON serialisation.

        Raises:
            ValueError: If the token has no exact decimal round trip through float.
        """
        value = float(token)
        if not Decimal(str(value)).is_finite() or Decimal(str(value)) != Decimal(token):
            raise ValueError("Cannot preserve this number")
        return value

    @classmethod
    def _exact(cls, token: str) -> float | Decimal:
        """Read a JSON decimal for a rule. A number that a float cannot hold stays a decimal.

        Returns:
            The number with its exact value.
        """
        try:
            return cls._number(token)
        except ValueError:
            return Decimal(token)

    @staticmethod
    def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        """Keep each named member.

        Returns:
            An object that can be written back with every field.

        Raises:
            ValueError: If two members have the same name.
        """
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Repeated JSON member")
        return value

    @classmethod
    def read(cls, exchange: Exchange, exact: bool = False) -> Self | None:
        """Validate the whole document before offering a body edit.

        Args:
            exchange: The request and the answer of the server.
            exact: Keep a number that a float cannot hold as a decimal, so a rule can compare it.

        Returns:
            The indexed document if the response supports body edits.
        """
        response = exchange.response
        encoding = (response.headers.get("content-encoding") or "identity").lower().strip()
        if exchange.request.method == "HEAD" or encoding not in ("gzip", "identity"):
            return None
        try:
            data = gzip.decompress(response.body.data) if encoding == "gzip" else response.body.data
        except (OSError, EOFError, zlib.error):
            return None
        return cls.parse(data, exact)

    @classmethod
    def parse(cls, data: bytes, exact: bool = False) -> Self | None:
        """Index the values of a JSON request or answer.

        Returns:
            The indexed document or None if the bytes cannot be written back.
        """
        try:
            charset = json.detect_encoding(data)

            # Keep the byte order mark in the text so writing it preserves the original byte order.
            if charset in ("utf-16", "utf-32"):
                charset += "-le" if data.startswith(b"\xff\xfe") else "-be"
            elif charset == "utf-8-sig":
                charset = "utf-8"
            text = data.decode(charset, errors="surrogatepass")
            value = json.loads(
                text.removeprefix("\ufeff"),
                parse_float=cls._exact if exact else cls._number,
                parse_constant=cls._number,
                object_pairs_hook=cls._object,
            )
            document = cls(text, charset, [])
            # JSON is already valid. Consume whole string runs without saving a backtrack per character.
            tokens = re.compile(r'"(?:[^"\\]++|\\.)*+"|[{}\[\],:]|[^\s{}\[\],:"]+').finditer(
                text, int(text.startswith("\ufeff"))
            )
            document._walk(value, (), tokens)
            return document
        except (ArithmeticError, ValueError, RecursionError):
            return None

    def _walk(self, value: Any, path: tuple[str | int, ...], tokens: Iterator[re.Match[str]]) -> Location:
        """Pair validated values with the tokens that spell them.

        Returns:
            The indexed location including its closing delimiter.
        """
        token = next(tokens)
        node = Location(value, path, token.start(), token.end(), token.start(), token.end())
        self.locations.append(node)
        if isinstance(value, (dict, list)):
            comma = None
            for key, child in value.items() if isinstance(value, dict) else enumerate(value):
                member = next(tokens).start() if isinstance(key, str) else None
                if member is not None:
                    next(tokens)
                item = self._walk(child, (*path, key), tokens)
                delimiter = next(tokens)
                if member is not None:
                    item.member_start = comma if comma is not None else member
                    item.member_end = item.end if comma is not None or delimiter[0] == "}" else delimiter.end()
                comma = delimiter.start()
                node.end = delimiter.end()
            if not value:
                node.end = next(tokens).end()
        return node

    def rewrite(self, response: HttpResponse, matches: list["Candidate"]) -> tuple[HttpResponse, tuple[Edit, ...]]:
        """Copy the original text between the matching locations.

        Returns:
            The changed response and each edit in document order.
        """
        parts: list[str] = []
        edits: list[Edit] = []
        cursor = 0
        for candidate in matches:
            location = candidate.location
            replacement = candidate.change.edit(location)
            token = json.dumps(replacement) if replacement is not None else None
            edits.append(Edit(location.path, self.text[location.start : location.end], token))
            start, end = (
                (location.start, location.end) if token is not None else (location.member_start, location.member_end)
            )
            parts.extend((self.text[cursor:start], token or ""))
            cursor = end
        parts.append(self.text[cursor:])
        headers = response.headers.without("content-encoding", *Headers.HEADERS_INVALIDATED_BY_BODY_CHANGE)
        return replace(
            response, body=Body("".join(parts).encode(self.encoding, errors="surrogatepass")), headers=headers
        ), tuple(edits)


@dataclass(slots=True)
class Candidate:
    """A body edit at one concrete location."""

    family: FaultFamily
    location: Location
    change: BodyChange


class ResponseFaults:
    """Find eligible edits using the same rules offline and at the proxy."""

    BODY_CHANGES = (MissingField(), EmptyList(), WrongId(), WrongValue())

    def __init__(self, operation: str, exchange: Exchange) -> None:
        """Keep the request context shared by the status and body families."""
        query = parse_qs(urlsplit(exchange.request.target).query, keep_blank_values=True)
        self.status = FaultFamily(operation, query.get("command", [None])[0], exchange.response.status, (), "status")
        self.exchange = exchange

    @staticmethod
    def changed_status(status: int) -> HTTPStatus:
        """Switch between success and failure.

        Returns:
            The status to send instead.
        """
        return HTTPStatus.BAD_REQUEST if 200 <= status < 300 else HTTPStatus.OK

    def candidates(self, document: JsonDocument) -> Iterator[Candidate]:
        """Group concrete locations by operation and folded path.

        Yields:
            Each eligible body edit.
        """
        for location in document.locations:
            path = tuple(None if isinstance(key, int) else key for key in location.path)
            for change in self.BODY_CHANGES:
                kind = change.kind(location)
                if kind:
                    yield Candidate(replace(self.status, path=path, change=kind), location, change)

    def families(self) -> Iterator[FaultFamily]:
        """List the status and body families this response exposes.

        Yields:
            Each family in document order.
        """
        yield self.status
        if document := JsonDocument.read(self.exchange):
            for candidate in self.candidates(document):
                yield candidate.family


@dataclass(slots=True)
class FaultInventory:
    """The distinct recorded tests that receive each family."""

    receivers: dict[FaultFamily, set[str]]
    tests: set[str]

    @classmethod
    def build(cls, recording: "Recording", api: ApiDescription) -> Self:
        """Read the exchanges in the recording.

        Returns:
            The families of documented operations and their receivers.
        """
        return cls.from_records(recording.records(), api)

    @classmethod
    def from_records(cls, records: Iterable["RecordedTest"], api: ApiDescription) -> Self:
        """Count receivers in the given recording order.

        Returns:
            The families of documented operations and their receivers.
        """
        match = lru_cache(maxsize=8192)(api.match)
        receivers = defaultdict[FaultFamily, set[str]](set)
        tests: set[str] = set()
        for record in records:
            tests.add(record.test.id)
            for exchange in record.exchanges:
                operation = match(exchange.request.method, exchange.request.target)
                if operation is not None:
                    for family in ResponseFaults(operation.name, exchange).families():
                        receivers[family].add(record.test.id)
        return cls(dict(receivers), tests)

    def save(self, path: Path) -> None:
        """Write the families in recording order with sorted test ids."""
        rows = [{**family.to_dict(), "tests": sorted(tests)} for family, tests in self.receivers.items()]
        write_private(path, json.dumps(rows, indent=1))

    def report(self, kept: set[str] | None = None) -> dict[str, object]:
        """Summarise exposure across tests.

        Returns:
            Counts by change, with single receivers and losses for the given suite.

        Raises:
            ValueError: If a kept id is missing from the recording.
        """
        if kept and (unknown := kept - self.tests):
            raise ValueError(f"Unknown kept test ids: {', '.join(sorted(unknown))}")
        kinds = Counter(family.kind for family in self.receivers)
        report: dict[str, object] = {
            "families": len(self.receivers),
            "per_change": dict(sorted(kinds.items())),
            "single_receiver": sum(len(tests) == 1 for tests in self.receivers.values()),
        }
        if kept is not None:
            report["no_kept_receiver"] = sum(tests.isdisjoint(kept) for tests in self.receivers.values())
        return report
