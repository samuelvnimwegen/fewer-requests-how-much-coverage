"""One layout for the recording of any REST API test suite."""

import base64
import binascii
import hashlib
import json
import math
import os
import re
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from io import UnsupportedOperation
from pathlib import Path
from typing import Any, Self, TextIO
from urllib.parse import parse_qsl, unquote, urlsplit

from lesstests.api_traffic.request_body_decompression import plain_body
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.privacy import private_file
from lesstests.suite.plugin.lesstests_marks import valid_id

PASSED = "passed"
SERVICE = re.compile(r"[A-Za-z0-9_-]+")
type _PackedCall = tuple[tuple[str, str, str, int | None], int, bytes, str]


@dataclass(frozen=True, slots=True)
class Call:
    """One request and its owner. A missing answer has a null status.

    The layout omits headers. Targets, bodies and test ids can contain secrets.
    """

    test: str
    method: str
    target: str
    status: int | None
    request_body: bytes = b""
    answer_body: bytes = b""
    service: str = ""
    codings: tuple[str, str] = ("", "")
    incomplete_upload: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        """Validate the service name and both coding labels.

        Raises:
            ValueError: If a label is invalid or an answer body has no status.
        """
        if type(self.incomplete_upload) is not bool or (self.incomplete_upload and self.request_body):
            raise ValueError("An incomplete upload needs a boolean flag and an empty request body.")
        if self.status is None and self.answer_body:
            raise ValueError("A request without a status cannot have an answer body.")
        if not isinstance(self.service, str) or (self.service and not SERVICE.fullmatch(self.service)):
            raise ValueError("Invalid service name.")
        if self.codings != ("", "") and (
            len(self.codings) != 2
            or any(c not in ("", "br", "gzip", "zstd", "deflate", "stacked", "other") for c in self.codings)
        ):
            raise ValueError("Invalid body coding labels.")

    @property
    def raw_path(self) -> str:
        """The path as sent, including leading and encoded slashes."""
        if self.target.startswith("/"):
            return self.target.partition("?")[0].partition("#")[0]
        return urlsplit(self.target).path

    @property
    def path(self) -> str:
        """The decoded path without its query."""
        return unquote(self.raw_path)

    @property
    def query(self) -> list[tuple[str, str]]:
        """The query as name and value pairs, empty values included."""
        return parse_qsl(urlsplit(self.target).query, keep_blank_values=True, errors="surrogateescape")

    @staticmethod
    def plain(data: bytes, coding: str = "", unreadable: Counter[str] | None = None) -> bytes:
        """Open a recorded body, preserving the gzip fallback for old files.

        Returns:
            The plain bytes, or an empty body for unreadable labelled data.
        """
        if (plain := plain_body(data, coding)) is not None:
            return plain
        if unreadable is not None:
            unreadable[coding] += 1
        return b""

    @classmethod
    def json_of(cls, data: bytes, coding: str = "") -> Any:
        """Read a body as JSON.

        Returns:
            The value, or None when the body is empty or no JSON.
        """
        data = cls.plain(data, coding)
        try:
            return json.loads(data) if data else None
        except (ValueError, RecursionError):
            return None

    @property
    def request_json(self) -> Any:
        """The request body as JSON, or None."""
        return self.json_of(self.request_body, self.codings[0])

    @property
    def answer_json(self) -> Any:
        """The answer body as JSON, or None."""
        return self.json_of(self.answer_body, self.codings[1])

    @property
    def exchange(self) -> Exchange:
        """The call as an exchange with plain bodies and no headers, which the traffic families read."""
        return self.open_exchange()

    def open_exchange(self, unreadable: Counter[str] | None = None) -> Exchange:
        """Count unreadable bodies on the coverage pass only.

        Returns:
            The exchange with its decoded bodies.
        """
        sent = Body(self.plain(self.request_body, self.codings[0], unreadable))
        received = Body(self.plain(self.answer_body, self.codings[1], unreadable))
        request = HttpRequest(self.method, self.target, Headers(), sent)
        # The traffic families need an exchange. Zero cannot count as a successful read or write.
        return Exchange(request, HttpResponse(self.status or 0, "", Headers(), received))

    def to_dict(self) -> dict[str, Any]:
        """Turn the call into one JSON line of the layout.

        Returns:
            The fields, with both bodies in base64.
        """
        return {
            **({"service": self.service} if self.service else {}),
            **({"codings": self.codings} if any(self.codings) else {}),
            **({"incomplete_upload": True} if self.incomplete_upload else {}),
            "test": self.test,
            "method": self.method,
            "target": self.target,
            "status": self.status,
            "request_body": base64.b64encode(self.request_body).decode("ascii"),
            "answer_body": base64.b64encode(self.answer_body).decode("ascii"),
        }

    @staticmethod
    def _body(raw: dict[str, Any], field: str) -> bytes:
        """Read a base64 body, allowing wrapped lines.

        Returns:
            The decoded bytes, or empty bytes for a missing body.

        Raises:
            ValueError: If the body is not base64.
        """
        value = raw.get(field)
        if value is None:
            return b""
        if isinstance(value, str):
            try:
                return binascii.a2b_base64(value, strict_mode=True)
            except ValueError:
                # Only a wrapped body gets here, or a broken one that fails again.
                pass
            try:
                return base64.b64decode(b"".join(value.encode("ascii").split()), validate=True)
            except ValueError:
                pass
        raise ValueError(f"Expected base64 in {field}")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a call written by `to_dict`.

        Returns:
            The call.
        """
        return cls(
            raw["test"],
            raw["method"],
            raw["target"],
            None if raw["status"] is None else int(raw["status"]),
            cls._body(raw, "request_body"),
            cls._body(raw, "answer_body"),
            raw.get("service", ""),
            tuple(raw.get("codings", ("", ""))),
            incomplete_upload=raw.get("incomplete_upload", False),
        )


@dataclass(slots=True)
class SuiteRecording:
    """The tests of one suite run in run order, their outcomes and every request with its owner.

    A test is named by the id its own runner takes, such as a pytest node id. A request belongs to the test that
    was running when it arrived. A request outside every test has no owner and is only counted.
    """

    tests: list[str]
    outcomes: dict[str, str]
    calls: list[Call]
    unowned: int = 0
    unanswered: int = 0
    incomplete_requests: dict[str, int] = field(default_factory=dict, kw_only=True)
    unseen_websockets: dict[str, int] = field(default_factory=dict, kw_only=True)
    mixed_rows: dict[str, int] = field(default_factory=dict, kw_only=True)
    retried: list[str] = field(default_factory=list, kw_only=True)
    source_sha256: str | None = field(default=None, kw_only=True, repr=False, compare=False)
    by_test: dict[str, list[Call]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Group the calls per test, in arrival order."""
        self.by_test = {test: [] for test in self.tests}
        for call in self.calls:
            self.by_test.setdefault(call.test, []).append(call)

    @property
    def requests(self) -> Counter[str]:
        """The number of requests each test owns."""
        return Counter(call.test for call in self.calls)

    def passed(self, test: str) -> bool:
        """Tell whether a test passed in the recorded run.

        Returns:
            True for a passed test.
        """
        return self.outcomes.get(test) == PASSED

    @property
    def head(self) -> dict[str, Any]:
        """The first line of the layout, before the calls."""
        head: dict[str, Any] = {"tests": self.tests, "outcomes": self.outcomes, "unowned": self.unowned}
        if self.unanswered:
            head["unanswered"] = self.unanswered
        if self.retried:
            head["retried"] = self.retried
        kept = {
            "incomplete_requests": self.incomplete_requests,
            "unseen_websockets": self.unseen_websockets,
            "mixed_rows": self.mixed_rows,
        }
        kept = {name: counts for name, counts in kept.items() if counts}
        if kept:
            # Older versions would drop these tests. They stop on a text in `unowned` and print it.
            head["unowned"] = f"Update lesstests to read {' and '.join(kept)}"
            head.update(unowned_count=self.unowned, **kept)
        return head

    def write_head(self, file: TextIO, count: int) -> None:
        """Declare how many owned requests follow, including when join spooled them to disk."""
        file.write(json.dumps({**self.head, "request_count": count}) + "\n")

    @staticmethod
    def check_count(head: dict[str, Any], actual: int) -> None:
        """Check the request count when the writer supplied one.

        Raises:
            ValueError: If the count is invalid or does not match the number of requests.
        """
        expected = head.get("request_count", actual)
        if type(expected) is not int or expected != actual:
            raise ValueError(f"Invalid request_count or incomplete recording. Found {actual} requests. Record again.")

    def save(self, path: Path) -> None:
        """Write the layout as JSON lines: one head line, then one line per request."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with private_file(path) as file:
            self.write_head(file, len(self.calls))
            file.writelines(json.dumps(call.to_dict()) + "\n" for call in self.calls)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a file written by `save`.

        Returns:
            The recording.
        """
        with path.open(encoding="utf-8", newline="") as file:
            source = SuiteFile(file)
            head = source.head
            calls = list(source)
            return cls(
                head.tests,
                head.outcomes,
                calls,
                head.unowned,
                head.unanswered,
                incomplete_requests=head.incomplete_requests,
                unseen_websockets=head.unseen_websockets,
                mixed_rows=head.mixed_rows,
                retried=head.retried,
                source_sha256=head.source_sha256,
            )


class SuiteFile:
    """A recording whose calls can be read again without holding their bodies in memory."""

    def __init__(self, file: TextIO, *, remember: bool = False) -> None:
        """Read the head and remember where the requests start.

        Raises:
            ValueError: If the file has no head or has invalid or duplicate test ids.
        """
        self.file = file
        self._remember = remember
        self._cache: list[Call | _PackedCall] | None = None
        self._initial = self._version()
        self._prefix = hashlib.sha256()
        for line in iter(file.readline, ""):
            self._prefix.update(line.encode("utf-8"))
            if line.strip():
                break
        else:
            raise ValueError(f"{file.name} holds no head line. Record again in a fresh folder.")
        raw = self._decode(line)
        if not isinstance(raw, dict):
            raise ValueError(f"{file.name} needs a recording head object")
        if raw.get("complete", True) is not True:
            raise ValueError("The recording is incomplete. Record the full suite again.")
        self._raw_head = raw
        tests = raw["tests"]
        if not isinstance(tests, list) or not all(map(valid_id, tests)):
            raise ValueError(f"{file.name} needs a list of test ids, each on one line")
        if len(set(tests)) != len(tests):
            raise ValueError(f"{file.name} has duplicate test ids in the head")
        unanswered = raw.get("unanswered", 0)
        if type(unanswered) is not int or unanswered < 0:
            raise ValueError(f"{file.name} needs a nonnegative unanswered count")
        unowned = int(raw.get("unowned_count", raw.get("unowned", 0)))
        self.head = SuiteRecording(tests, dict(raw["outcomes"]), [], unowned, unanswered)
        self.head.incomplete_requests = self._counts("incomplete_requests", unanswered)
        self.head.unseen_websockets = self._counts("unseen_websockets")
        self.head.mixed_rows = self._counts("mixed_rows")
        self.head.retried = [test for test in raw.get("retried", []) if test in self.head.by_test]
        self.start = file.tell() if file.seekable() else None
        self.requests: Counter[str] = Counter()

    def _counts(self, name: str, most: float = math.inf) -> dict[str, int]:
        """Read the tests that every pick keeps for one reason.

        Returns:
            The number of cases per passing test.

        Raises:
            ValueError: If a count is invalid or belongs to no passing test.
        """
        counts = self._raw_head.get(name, {})
        if (
            not isinstance(counts, dict)
            or any(not self.head.passed(test) or type(n) is not int or n < 1 for test, n in counts.items())
            or not self.head.by_test.keys() >= counts.keys()
            or sum(counts.values()) > most
        ):
            raise ValueError(f"{self.file.name} needs valid {name} counts for passing tests")
        return counts

    def _decode(self, line: str) -> Any:
        """Read one line from the recording.

        Returns:
            The decoded JSON value.

        Raises:
            ValueError: If a line is malformed or incomplete.
        """
        try:
            return json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"Invalid JSON in {self.file.name}. Check free space. Record again in a fresh folder."
            ) from error

    def _version(self) -> tuple[int, int, int] | None:
        if not self.file.seekable():
            return None
        try:
            info = os.fstat(self.file.fileno())
        except UnsupportedOperation:
            return None
        return info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def __iter__(self) -> Iterator[Call]:
        """Read and count requests in file order.

        Yields:
            One call at a time.

        Raises:
            ValueError: If the file changed, the request count is wrong or a request names an unknown test.
        """
        if self._cache is None:
            yield from self._read()
        else:
            for saved in self._cache:
                if isinstance(saved, Call):
                    yield saved
                else:
                    head, split, payload, service = saved
                    data = zlib.decompress(payload, -15)
                    yield Call(*head, data[:split], data[split:], service)
        if self._version() != self._initial:
            raise ValueError(f"{self.file.name} changed while reading. Wait for recording to finish and try again.")
        SuiteRecording.check_count(self._raw_head, self.requests.total())
        unknown = self.requests.keys() - self.head.by_test.keys()
        if unknown:
            raise ValueError(f"{self.file.name} has requests of tests the head does not list, such as {min(unknown)}")

    def _read(self) -> Iterator[Call]:
        """Keep a bounded cache for later passes.

        Yields:
            One call at a time.
        """
        cache: list[Call | _PackedCall] = []
        size = 0
        if self.start is not None:
            self.file.seek(self.start)
        self.requests.clear()
        # Hash only the first complete pass, including blank lines and the original line endings.
        digest = self._prefix.copy() if self.head.source_sha256 is None else None
        for line in self.file:
            if digest is not None:
                digest.update(line.encode("utf-8"))
            if line.strip():
                call = Call.from_dict(self._decode(line))
                self.requests[call.test] += 1
                yield call
                if self._remember:
                    size += len(call.test) + len(call.method) + len(call.target) + len(call.service)
                    length = len(call.request_body) + len(call.answer_body)
                    if length > 4096 and not any(call.codings) and not call.incomplete_upload:
                        payload = zlib.compress(call.request_body + call.answer_body, 1, -15)
                        head = call.test, call.method, call.target, call.status
                        cache.append((head, len(call.request_body), payload, call.service))
                        size += len(payload)
                        self._remember = len(payload) < length
                    else:
                        cache.append(call)
                        size += length
                    if not self._remember or size > 16 * 1024 * 1024 or len(cache) > 65536:
                        cache.clear()
                        self._remember = False
        if digest is not None:
            self.head.source_sha256 = digest.hexdigest()
        self._cache = cache if self._remember else None


class SuiteParts:
    """Read several recordings as one while checking each file on its own."""

    def __init__(self, parts: list[SuiteFile], same_api: bool) -> None:
        """Combine the heads in argument order.

        Raises:
            ValueError: If two parts use the same test id.
        """
        self.parts = parts
        self.same_api = same_api
        self.requests: Counter[str] = Counter()
        tests = [test for part in parts for test in part.head.tests]
        if len(set(tests)) != len(tests):
            raise ValueError("Found duplicate test ids across recordings. Use distinct ids for each part.")
        outcomes = {t: part.head.outcomes[t] for part in parts for t in part.head.tests if t in part.head.outcomes}
        self.head = SuiteRecording(
            tests,
            outcomes,
            [],
            sum(p.head.unowned for p in parts),
            sum(p.head.unanswered for p in parts),
            incomplete_requests={test: n for p in parts for test, n in p.head.incomplete_requests.items()},
            unseen_websockets={test: n for p in parts for test, n in p.head.unseen_websockets.items()},
            mixed_rows={test: n for p in parts for test, n in p.head.mixed_rows.items()},
            retried=[test for part in parts for test in part.head.retried],
        )

    def __iter__(self) -> Iterator[Call]:
        """Keep services distinct across all parts.

        Yields:
            Calls in recording order.

        Raises:
            ValueError: If unnamed calls might refer to different APIs.
        """
        named = set[bool]()
        origins = set[tuple[str, str]]()
        for part in self.parts:
            for call in part:
                named.add(bool(call.service))
                if not call.service:
                    if not self.same_api:
                        raise ValueError("Use --same-api only for parts of one API, or record with service names.")
                    url = urlsplit(call.target)
                    if url.netloc:
                        origins.add((url.scheme, url.netloc))
                if len(named) > 1 or len(origins) > 1:
                    raise ValueError("Use consistent service names for all calls when combining different APIs.")
                yield call
        self.requests = Counter({t: n for p in self.parts for t, n in p.requests.items()})


type SuiteSource = SuiteFile | SuiteParts
