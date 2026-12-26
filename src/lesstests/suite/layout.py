"""One layout for the recording of any REST API test suite."""

import base64
import gzip
import json
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self
from urllib.parse import parse_qsl, unquote, urlsplit

from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse

PASSED = "passed"


@dataclass(frozen=True, slots=True)
class Call:
    """One request with the test that sent it and the answer it got.

    The layout keeps no headers, so no token or authorization value enters it.
    """

    test: str
    method: str
    target: str
    status: int
    request_body: bytes = b""
    answer_body: bytes = b""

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
    def plain(data: bytes) -> bytes:
        """Open a gzip body. A body that only looks like gzip stays as it is.

        Returns:
            The plain bytes.
        """
        try:
            return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
        except (OSError, EOFError, zlib.error):
            return data

    @classmethod
    def json_of(cls, data: bytes) -> Any:
        """Read a body as JSON.

        Returns:
            The value, or None when the body is empty or no JSON.
        """
        data = cls.plain(data)
        try:
            return json.loads(data) if data else None
        except (ValueError, RecursionError):
            return None

    @property
    def request_json(self) -> Any:
        """The request body as JSON, or None."""
        return self.json_of(self.request_body)

    @property
    def answer_json(self) -> Any:
        """The answer body as JSON, or None."""
        return self.json_of(self.answer_body)

    @property
    def exchange(self) -> Exchange:
        """The call as an exchange with plain bodies and no headers, which the traffic families read."""
        request = HttpRequest(self.method, self.target, Headers(), Body(self.plain(self.request_body)))
        return Exchange(request, HttpResponse(self.status, "", Headers(), Body(self.plain(self.answer_body))))

    def to_dict(self) -> dict[str, Any]:
        """Turn the call into one JSON line of the layout.

        Returns:
            The fields, with both bodies in base64.
        """
        return {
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
            int(raw["status"]),
            cls._body(raw, "request_body"),
            cls._body(raw, "answer_body"),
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
        return {"tests": self.tests, "outcomes": self.outcomes, "unowned": self.unowned}

    def save(self, path: Path) -> None:
        """Write the layout as JSON lines: one head line, then one line per request."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as file:
            file.write(json.dumps(self.head) + "\n")
            file.writelines(json.dumps(call.to_dict()) + "\n" for call in self.calls)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a file written by `save`.

        Returns:
            The recording.

        Raises:
            ValueError: If the file is empty, the test ids cannot form a list, a request names an unknown
                test or a body is not base64.
        """
        with path.open(encoding="utf-8") as file:
            lines = [line for line in file if line.strip()]
        if not lines:
            raise ValueError(f"{path} holds no head line")
        head = json.loads(lines[0])
        tests = head["tests"]
        if not isinstance(tests, list) or any(
            not isinstance(test, str) or not test.strip() or test.splitlines() != [test] for test in tests
        ):
            raise ValueError(f"{path} needs a list of test ids, each on one line")
        if len(set(tests)) != len(tests):
            raise ValueError(f"{path} has duplicate test ids in the head")
        calls = [Call.from_dict(json.loads(line)) for line in lines[1:]]
        unknown = {call.test for call in calls}.difference(tests)
        if unknown:
            raise ValueError(f"{path} has requests of tests the head does not list, such as {sorted(unknown)[0]}")
        return cls(tests, dict(head["outcomes"]), calls, int(head.get("unowned", 0)))
