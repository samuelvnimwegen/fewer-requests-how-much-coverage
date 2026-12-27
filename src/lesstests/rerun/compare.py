"""Compares two runs of the same tests: outcome, the requests and statuses, and the answer bodies."""

import gzip
import json
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Self
from urllib.parse import parse_qsl, urlencode, urlsplit

from lesstests.api_traffic.request_response import Exchange
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording


@dataclass(frozen=True, slots=True)
class Call:
    """The method, path and status of one exchange. The query pairs are sorted, since their order may vary."""

    method: str
    target: str
    status: int

    @classmethod
    def of(cls, exchange: Exchange) -> Self:
        """Read one exchange.

        Returns:
            The call.
        """
        parts = urlsplit(exchange.request.target)
        query = sorted(parse_qsl(parts.query, keep_blank_values=True, errors="surrogateescape"))
        target = parts.path + ("?" + urlencode(query, errors="surrogateescape") if query else "")
        return cls(exchange.request.method.upper(), target, exchange.response.status)

    def __str__(self) -> str:
        """Write the call as `GET /v2/pet/1 200`.

        Returns:
            The text.
        """
        return f"{self.method} {self.target} {self.status}"


class AnswerFields:
    """The leaves of an answer by path, with exact decimals and JSON text for other JSON values."""

    _ESCAPE = str.maketrans({char: "\\" + char for char in ".[]\\"})
    _INDEX = re.compile(r"\[\d+\]")

    @classmethod
    def of(cls, exchange: Exchange) -> dict[str, Any]:
        """Read the body of the answer. The recording keeps a gzip body compressed.

        Returns:
            Each leaf value by its path.
        """
        response = exchange.response
        data = response.body.data
        try:
            if "gzip" in (response.headers.get("Content-Encoding") or "").lower():
                data = gzip.decompress(data)
            return dict(cls._leaves(json.loads(data, parse_float=Decimal), "$"))
        except (ValueError, InvalidOperation, OSError, EOFError, zlib.error, RecursionError):
            return {"$": data}

    @classmethod
    def changed(cls, first: Exchange, second: Exchange) -> set[str]:
        """Find the paths whose value differs, or that only one answer has.

        Returns:
            The paths.
        """
        one, two = cls.of(first), cls.of(second)
        missing = object()
        return {path for path in one.keys() | two.keys() if one.get(path, missing) != two.get(path, missing)}

    @classmethod
    def general(cls, path: str) -> str:
        """Drop the list positions, so a field counts the same in every item of a list.

        Returns:
            The path with `[]` for each position.
        """
        return cls._INDEX.sub("[]", path)

    @classmethod
    def _leaves(cls, value: Any, path: str) -> Iterator[tuple[str, Any]]:
        if isinstance(value, dict) and value:
            for key, item in value.items():
                yield from cls._leaves(item, f"{path}.{key.translate(cls._ESCAPE)}")
        elif isinstance(value, list) and value:
            for number, item in enumerate(value):
                yield from cls._leaves(item, f"{path}[{number}]")
        else:
            # The JSON text keeps `true` apart from `1`, which Python counts as equal.
            yield path, value if isinstance(value, Decimal) else json.dumps(value)


@dataclass(slots=True)
class RunDifference:
    """How one test differs between two runs. Empty fields mean the runs agree on that part."""

    test: str
    outcomes: tuple[str, str] | None = None
    calls: tuple[list[str], list[str]] | None = None
    fields: list[str] = field(default_factory=list)
    errors: frozenset[int] = frozenset()

    @property
    def differs(self) -> bool:
        """Whether any part differs."""
        return self.outcomes is not None or self.calls is not None or bool(self.fields)

    @property
    def only_error_bodies(self) -> bool:
        """Whether only fields of answers with a 5xx status differ, such as a stack trace.

        The calls agree here, so both runs got the same status in each exchange.
        """
        numbers = {int(entry.split(" ", 1)[0]) for entry in self.fields}
        return self.outcomes is None and self.calls is None and bool(numbers) and numbers <= self.errors

    def to_dict(self) -> dict[str, Any]:
        """Turn the difference into JSON friendly data.

        Returns:
            The difference as a dict.
        """
        return {"test": self.test, "outcomes": self.outcomes, "calls": self.calls, "fields": self.fields}

    @classmethod
    def between(cls, first: RecordedTest, second: RecordedTest, ignored: frozenset[str] = frozenset()) -> Self:
        """Compare one test of two runs. Fields in `ignored`, like `2 $.tags[].name`, don't count.

        An ignored field names the exchange number and the path without list positions.

        Returns:
            The difference, which may be empty.
        """
        difference = cls(first.test.id)
        if first.outcome != second.outcome:
            difference.outcomes = (first.outcome.value, second.outcome.value)
        calls = [[str(Call.of(exchange)) for exchange in record.exchanges] for record in (first, second)]
        if calls[0] != calls[1]:
            difference.calls = (calls[0], calls[1])
            return difference
        difference.errors = frozenset(
            number for number, exchange in enumerate(first.exchanges, start=1) if exchange.response.status >= 500
        )
        for number, pair in enumerate(zip(first.exchanges, second.exchanges, strict=True), start=1):
            paths = AnswerFields.changed(*pair)
            kept = [path for path in paths if f"{number} {AnswerFields.general(path)}" not in ignored]
            difference.fields += sorted(f"{number} {path}" for path in kept)
        return difference


@dataclass(slots=True)
class NoiseFields:
    """The body fields that differ between two runs of the reference arm, by test and exchange number.

    A comparison leaves them out in the same exchange only, so noise in a login answer hides nothing in a later answer.
    """

    by_test: dict[str, frozenset[str]] = field(default_factory=dict)
    unstable: list[RunDifference] = field(default_factory=list)

    @classmethod
    def between(cls, first: Recording, second: Recording) -> Self:
        """Compare two runs of the reference arm.

        A test whose outcome or calls differ goes to `unstable`, since its bodies can't be paired.

        Returns:
            The noise.
        """
        noise = cls()
        others = {record.test: record for record in second.records()}
        for record in first.records():
            if record.test not in others:
                continue
            difference = RunDifference.between(record, others[record.test])
            if difference.outcomes is not None or difference.calls is not None:
                noise.unstable.append(difference)

            # A field reads `2 $.tags[0].name`, so the exchange number stays and only the list positions go.
            paths = {AnswerFields.general(path) for path in difference.fields}
            if paths:
                noise.by_test[record.test.id] = frozenset(paths)
        return noise

    def of(self, test: str) -> frozenset[str]:
        """Find the noisy fields of one test.

        Returns:
            The exchange numbers with their general paths, empty when the test had none.
        """
        return self.by_test.get(test, frozenset())

    def to_dict(self) -> dict[str, Any]:
        """Turn the noise into JSON friendly data.

        Returns:
            The noise as a dict.
        """
        return {
            "fields": {test: sorted(paths) for test, paths in sorted(self.by_test.items())},
            "unstable": [difference.to_dict() for difference in self.unstable],
        }


@dataclass(slots=True)
class RunComparison:
    """Every test of a base run against the same test in another run, with the noise of the base arm left out.

    A test that differs only in the body of a 5xx answer goes to `error_bodies`, apart from the other differences.
    """

    differences: list[RunDifference]
    missing: list[str]
    tests: int
    noise: NoiseFields
    error_bodies: list[RunDifference] = field(default_factory=list)

    @classmethod
    def of(cls, base: Recording, other: Recording, noise: NoiseFields) -> Self:
        """Compare the runs test by test.

        Returns:
            The comparison, with the tests only one run has in `missing`.
        """
        first = {record.test.id: record for record in base.records()}
        second = {record.test.id: record for record in other.records()}
        shared = sorted(first.keys() & second.keys())
        differences = [RunDifference.between(first[test], second[test], noise.of(test)) for test in shared]
        missing = sorted(first.keys() ^ second.keys())
        errors = [difference for difference in differences if difference.only_error_bodies]
        others = [difference for difference in differences if difference.differs and not difference.only_error_bodies]
        return cls(others, missing, len(first), noise, errors)

    def counts(self) -> dict[str, int]:
        """Count the tests that differ in each part, and the unstable ones of the noise. One test can count in several.

        Returns:
            The counts.
        """
        return {
            "tests": self.tests,
            "differ": len(self.differences),
            "outcome": sum(difference.outcomes is not None for difference in self.differences),
            "calls": sum(difference.calls is not None for difference in self.differences),
            "fields": sum(bool(difference.fields) for difference in self.differences),
            "missing": len(self.missing),
            "unstable": len(self.noise.unstable),
            "error_bodies": len(self.error_bodies),
        }

    def to_dict(self) -> dict[str, Any]:
        """Turn the comparison into JSON friendly data.

        Returns:
            The comparison as a dict.
        """
        return {
            "counts": self.counts(),
            "differences": [difference.to_dict() for difference in self.differences],
            "error_bodies": [difference.to_dict() for difference in self.error_bodies],
            "missing": self.missing,
            "noise": self.noise.to_dict(),
        }
