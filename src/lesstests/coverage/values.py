"""The eighth criterion, parameter value coverage, which RESTCov does not count.

It follows Martin-Lopez, Segura and Ruiz-Cortes (A-TEST 2019). Only parameters with a closed set of values count,
which means an enum or a boolean. One item is one value of one parameter of one operation, sent by a request.
"""

import gzip
import hashlib
import json
import re
import zlib
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self
from urllib.parse import parse_qsl, unquote, urlsplit

from lesstests.api_traffic.api_specification import METHODS, ApiDescription
from lesstests.api_traffic.request_response import Exchange, HttpRequest
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.privacy import write_private
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest

# Swagger 2 `collectionFormat` and OpenAPI 3 `style` name the separator of a list sent as one text.
_SEPARATORS = {"csv": ",", "ssv": " ", "tsv": "\t", "pipes": "|", "spaceDelimited": " ", "pipeDelimited": "|"}


@dataclass(frozen=True, slots=True)
class ValueDomain:
    """The closed set of values of one parameter, like the three values of `status` on `GET /pet/findByStatus`.

    Body fields are named by their path, like `tags[].name`. `separator` splits a list sent as one text.
    """

    location: str
    name: str
    values: tuple[Any, ...]
    separator: str | None = None

    @staticmethod
    def child(path: str, name: str) -> str:
        """Append a JSON field name without treating its punctuation as part of the path.

        Returns:
            The child path, with an empty or ambiguous name in quotes and brackets.
        """
        if not name or any(char in name for char in ".[]\\"):
            return f"{path}[{json.dumps(name)}]"
        return f"{path}.{name}" if path else name

    @staticmethod
    def text_of(value: Any) -> str:
        """Write one documented value as text, the way it shows in an item.

        Returns:
            The text, like `sold`, `true` or `3`.
        """
        return value if isinstance(value, str) else json.dumps(value)

    def item(self, operation: str, value: Any) -> CoverageItem:
        """Name the item of one documented value.

        Returns:
            The item, like `GET /pet/findByStatus query:status=sold`.
        """
        text = self.text_of(value)
        # When two JSON values have the same text, quoting every string also keeps '"true"' distinct from 'true'.
        if (
            self.location == "body"
            and isinstance(value, str)
            and len({self.text_of(v) for v in self.values}) < len(self.values)
        ):
            text = json.dumps(value)
        name = json.dumps(self.name) if "=" in self.name or self.name.startswith('"') else self.name
        key = f"{operation} {self.location}:{name}={text}"
        return CoverageItem(Criterion.PARAMETER_VALUE, key)

    def sent(self, request: "SentRequest") -> Iterator[Any]:
        """Find the documented values the request sends for this parameter.

        Yields:
            Each documented value the request holds.
        """
        if self.location == "body":
            for found in request.fields(self.name):
                yield from (value for value in self.values if self._same_json(value, found))
            return
        for text in request.texts(self.location, self.name):
            for part in (piece.strip() for piece in text.split(self.separator)) if self.separator else [text]:
                yield from (value for value in self.values if self._same_text(value, part))

    @staticmethod
    def _same_json(value: Any, found: Any) -> bool:
        """Compare a JSON value with a documented one. The string `"true"` is not the boolean `true`.

        Returns:
            True when both have the same JSON type and value.
        """
        if isinstance(value, bool) or isinstance(found, bool):
            return value is found
        if isinstance(value, int | float) and isinstance(found, int | float):
            return value == found
        return type(value) is type(found) and value == found

    @classmethod
    def _same_text(cls, value: Any, text: str) -> bool:
        """Compare a value sent as text with a documented one. A boolean ignores case.

        Returns:
            True when the text spells the documented value.
        """
        if isinstance(value, bool):
            return text.lower() == cls.text_of(value)
        return text == cls.text_of(value)


class SentRequest:
    """The values one request sends, read once per place."""

    def __init__(self, request: HttpRequest, path: str, template: str) -> None:
        """Read the query, the path values, the form fields and the JSON body leaves of a request."""
        self._headers = request.headers

        # RESTCov reads the query with `parse_qs`, which drops blank values, so they count for nothing here too.
        self._query = parse_qsl(urlsplit(request.target).query)
        found = self.path_pattern(template).fullmatch(path)
        self.split = found is not None
        names = re.findall(r"\{([^/}]+)\}", template)
        self._path = list(zip(names, map(unquote, found.groups()), strict=True)) if found else []
        data = self._unpacked(request.body.data)
        content_type = (request.headers.get("content-type") or "").lower()
        form = "x-www-form-urlencoded" in content_type
        self._form = parse_qsl(data.decode("utf-8", "replace")) if form else []
        self.leaves: dict[str, list[Any]] = {}
        if data and not form:
            with suppress(ValueError, RecursionError):
                self._walk(json.loads(data), "")

    @staticmethod
    def path_pattern(template: str) -> re.Pattern[str]:
        """Turn a path template into a pattern with one group per name, like `/files/{name}.{ext}`.

        Returns:
            The pattern. The text between the names is matched as it is.
        """
        pieces = re.split(r"\{[^/}]+\}", template)
        return re.compile("([^/]+)".join(re.escape(piece) for piece in pieces))

    def fields(self, name: str) -> list[Any]:
        """List the JSON values sent for one body field.

        Returns:
            The values in the order sent.
        """
        return self.leaves.get(name, [])

    def texts(self, location: str, name: str) -> list[str]:
        """List the texts sent for one parameter. Header names ignore case.

        Returns:
            The values in the order sent.
        """
        if location == "header":
            return [value.strip() for key, value in self._headers.pairs if key.lower() == name]
        pairs = {"query": self._query, "path": self._path, "form": self._form}.get(location, [])
        return [value for key, value in pairs if key == name]

    @staticmethod
    def _unpacked(data: bytes) -> bytes:
        """Unpack a gzip body. A broken one stays as it is.

        Returns:
            The body bytes.
        """
        if data.startswith(b"\x1f\x8b"):
            with suppress(OSError, EOFError, zlib.error):
                return gzip.decompress(data)
        return data

    def _walk(self, value: Any, path: str) -> None:
        """Keep every scalar of a JSON body under its field path."""
        if isinstance(value, list):
            for entry in value:
                self._walk(entry, path + "[]")
        elif isinstance(value, dict):
            for key, entry in value.items():
                self._walk(entry, ValueDomain.child(path, key))
        else:
            self.leaves.setdefault(path, []).append(value)


class DomainReader:
    """Finds the closed value sets of every operation in an OpenAPI 3 or Swagger 2 document.

    Every local `$ref` is followed, unlike RESTCov, since a closed set often sits in a shared schema.
    """

    def __init__(self, document: dict[str, Any]) -> None:
        """Keep the document."""
        self._document = document
        self._swagger = "swagger" in document

    def operations(self) -> dict[str, list[ValueDomain]]:
        """Read the closed sets per operation.

        Returns:
            The sets of every operation that has one, keyed like `GET /pet/findByStatus`.
        """
        found: dict[str, list[ValueDomain]] = {}
        for path, item in (self._document.get("paths") or {}).items():
            if not isinstance(item, dict):
                continue
            for method, operation in item.items():
                if method.lower() not in METHODS or not isinstance(operation, dict):
                    continue
                parameters = self._parameters(item.get("parameters")) | self._parameters(operation.get("parameters"))
                domains = [domain for parameter in parameters.values() for domain in self._parameter(parameter)]
                domains += self._request_body(operation.get("requestBody"))
                if domains:
                    found[f"{method.upper()} {path}"] = self._joined(domains)
        return found

    @staticmethod
    def _joined(domains: list[ValueDomain]) -> list[ValueDomain]:
        """Join the sets of one place and name, such as one body under two JSON media types.

        Returns:
            One set per place and name, so no value counts twice in the total.
        """
        joined: dict[tuple[str, str], ValueDomain] = {}
        for domain in domains:
            known = joined.get((domain.location, domain.name))
            values: dict[str, Any] = {}
            for value in (*(known.values if known else ()), *domain.values):
                # The body matcher treats 1 and 1.0 as equal. Text parameters need their exact spelling.
                numeric = domain.location == "body" and isinstance(value, float) and value.is_integer()
                values.setdefault(json.dumps(int(value) if numeric else value), value)
            separator = known.separator if known else domain.separator
            joined[domain.location, domain.name] = ValueDomain(
                domain.location, domain.name, (*values.values(),), separator
            )
        return list(joined.values())

    def _parameters(self, raw: Any) -> dict[tuple[str, str], dict[str, Any]]:
        """Resolve a parameter list. An operation's parameter replaces a path level one of the same place and name.

        Returns:
            The parameters by place and name.
        """
        resolved = (self._resolve(entry, frozenset())[0] for entry in raw or [])
        return {(p["in"], p["name"]): p for p in resolved if isinstance(p, dict) and p.get("in") and p.get("name")}

    def _parameter(self, parameter: dict[str, Any]) -> list[ValueDomain]:
        """Read the closed set of one parameter.

        Returns:
            Its sets. A body parameter can hold many, every other parameter at most one.
        """
        place = parameter["in"]
        if place == "body":
            return self._fields("body", parameter.get("schema"))
        location = "form" if place == "formData" else place
        if location not in ("query", "header", "path", "form"):
            return []
        # A Swagger 2 parameter holds its own type, an OpenAPI 3 one has a schema. Both may use allOf and the like.
        found = self._collect(parameter if self._swagger else parameter.get("schema"))
        values = {json.dumps(value): value for value in (*found.get("", ()), *found.get("[]", ()))}
        name = str(parameter["name"]).lower() if location == "header" else str(parameter["name"])
        separator = self._separator(location, parameter) if "[]" in found else None
        return [ValueDomain(location, name, (*values.values(),), separator)] if values else []

    def _separator(self, location: str, parameter: dict[str, Any]) -> str | None:
        """Find how a list parameter is sent as text. None means each value has its own key.

        Returns:
            The separator, or None.
        """
        if self._swagger:
            fmt = parameter.get("collectionFormat", "csv")
            return None if fmt == "multi" else _SEPARATORS.get(fmt, ",")
        style = parameter.get("style", "form" if location in ("query", "form") else "simple")
        if style == "form":
            return None if parameter.get("explode", True) else ","
        return _SEPARATORS.get(style, ",")

    def _request_body(self, raw: Any) -> list[ValueDomain]:
        """Read the closed sets of an OpenAPI 3 request body, as JSON fields or form fields.

        Returns:
            The sets.
        """
        body, _ = self._resolve(raw, frozenset())
        contents = body.get("content") if isinstance(body, dict) else None
        domains: list[ValueDomain] = []
        for media, content in (contents or {}).items():
            schema = content.get("schema") if isinstance(content, dict) else None
            if "json" in media:
                domains += self._fields("body", schema)
            elif "x-www-form-urlencoded" in media:
                domains += self._fields("form", schema)
        return domains

    def _fields(self, location: str, schema: Any) -> list[ValueDomain]:
        """Read the closed sets of every field of a body schema, joining what several branches say.

        Returns:
            One set per field path.
        """
        return [
            ValueDomain(location, path, values)
            for path, values in self._collect(schema, body=location == "body").items()
        ]

    def _collect(self, schema: Any, *, body: bool = False) -> dict[str, tuple[Any, ...]]:
        """Walk a schema and join what several branches say about one path.

        Returns:
            The closed set of every path, like `""` for the schema itself and `[]` for its list items.
        """
        merged: dict[str, dict[str, Any]] = {}
        for path, values in self._walk(schema, "", frozenset(), body):
            merged.setdefault(path, {}).update({json.dumps(value): value for value in values})
        return {path: tuple(values.values()) for path, values in merged.items()}

    def _walk(self, schema: Any, path: str, seen: frozenset[str], body: bool) -> Iterator[tuple[str, tuple[Any, ...]]]:
        """Visit a schema and every schema under it.

        Yields:
            Each field path with its closed set.
        """
        schema, seen = self._resolve(schema, seen)
        if not isinstance(schema, dict):
            return
        if values := self._closed(schema):
            yield path, values
        for key in ("allOf", "oneOf", "anyOf"):
            for branch in schema.get(key) or []:
                yield from self._walk(branch, path, seen, body)
        for name, field in (schema.get("properties") or {}).items():
            child = f"{path}.{name}" if path else name
            if body:
                child = ValueDomain.child(path, name)
            yield from self._walk(field, child, seen, body)
        if "items" in schema:
            yield from self._walk(schema["items"], path + "[]", seen, body)

    @staticmethod
    def _closed(schema: Any) -> tuple[Any, ...]:
        """Read the closed set of one schema.

        Returns:
            The enum values, both booleans for a boolean, or nothing.
        """
        if not isinstance(schema, dict):
            return ()
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            return tuple({json.dumps(value): value for value in schema["enum"]}.values())
        if "const" in schema:
            return (schema["const"],)
        kind = schema.get("type")
        return (True, False) if kind == "boolean" or isinstance(kind, list) and "boolean" in kind else ()

    def _resolve(self, entry: Any, seen: frozenset[str]) -> tuple[Any, frozenset[str]]:
        """Follow local `$ref`s. A cycle stops at its second visit.

        Returns:
            The schema the reference points at, or None for a cycle, with the references visited.
        """
        while isinstance(entry, dict) and isinstance(entry.get("$ref"), str):
            reference = entry["$ref"]
            if reference in seen or not reference.startswith("#/"):
                return None, seen
            seen = seen | {reference}
            entry = self._pointer(reference)
        return entry, seen

    def _pointer(self, reference: str) -> Any:
        """Read a JSON pointer like `#/definitions/Pet`.

        Returns:
            The value it points at, or None.
        """
        found: Any = self._document
        for part in reference[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            found = found.get(part) if isinstance(found, dict) else None
        return found


@dataclass(slots=True)
class ValueCount:
    """The parameter value items of every test of a recording."""

    per_test: dict[JavaTest, CoverageSet]
    documented: int
    unsplit: list[str]

    def note(self) -> str | None:
        """Say which path templates the counter could not split.

        Returns:
            A plain note, or None when every path was split.
        """
        if not self.unsplit:
            return None
        return (
            f"The path values of {len(self.unsplit)} operations could not be read, such as {self.unsplit[0]}. "
            "They give no parameter value item."
        )


class ParameterValues:
    """Counts the parameter value items each test reaches, and keeps them in their own file next to RESTCov's."""

    # A saved count from another reader is counted again, so a fix to the reader reaches old recordings.
    READER = 4
    FILE = "parameter-values.json"

    def __init__(self, api: ApiDescription, domains: dict[str, list[ValueDomain]], spec_sha256: str = "") -> None:
        """Keep the operations, their closed sets and the hash of the description they come from."""
        self._api = api
        self._domains = domains
        self._spec_sha256 = spec_sha256

    @classmethod
    def load(cls, spec: Path, base_path: str | None = None) -> Self:
        """Read an API description.

        Returns:
            The counter.
        """
        digest = hashlib.sha256(spec.read_bytes()).hexdigest()
        domains = DomainReader(ApiDescription.document(spec)).operations()
        return cls(ApiDescription.load(spec, base_path), domains, digest)

    @classmethod
    def for_recording(cls, recording: Recording) -> Self | None:
        """Read the API description a recording names.

        Returns:
            The counter, or None when the recording names no description that exists.
        """
        meta = recording.meta()
        spec = Path(meta["spec"]) if meta.get("spec") else None
        return cls.load(spec, meta.get("restcov_base_path")) if spec and spec.is_file() else None

    @property
    def documented(self) -> int:
        """The number of documented values, the total of the criterion."""
        return sum(len(domain.values) for domains in self._domains.values() for domain in domains)

    def items(self, exchanges: Iterable[Exchange], unsplit: set[str] | None = None) -> CoverageSet:
        """Collect the items some exchanges reach. Operations whose path could not be split go into `unsplit`.

        Returns:
            The parameter value items.
        """
        found: set[CoverageItem] = set()
        for exchange in exchanges:
            request = exchange.request
            operation = self._api.match(request.method, request.target)
            domains = self._domains.get(operation.name, []) if operation else []
            if not operation or not domains:
                continue
            sent = SentRequest(request, self._api.path_of(request.target), operation.path)
            if not sent.split and unsplit is not None:
                unsplit.add(operation.name)
            found |= {domain.item(operation.name, value) for domain in domains for value in domain.sent(sent)}
        return CoverageSet(found)

    def count(self, records: Iterable[RecordedTest]) -> ValueCount:
        """Count the items of every test.

        Returns:
            The count.
        """
        unsplit: set[str] = set()
        per_test = {record.test: self.items(record.exchanges, unsplit) for record in records}
        return ValueCount(per_test, self.documented, sorted(unsplit))

    def save(self, recording: Recording, count: ValueCount) -> None:
        """Write the count next to RESTCov's `coverage.json`, which stays in the format every version reads."""
        raw = {
            "reader": self.READER,
            "spec_sha256": self._spec_sha256,
            "documented": count.documented,
            "unsplit": count.unsplit,
            "tests": {test.id: sorted(item.key for item in items.items) for test, items in count.per_test.items()},
        }
        path = recording.folder / "coverage" / self.FILE
        path.parent.mkdir(parents=True, exist_ok=True)

        # A new file and a rename, so a job that reads at the same time never sees half a file.
        partial = path.with_suffix(".partial")
        write_private(partial, json.dumps(raw, indent=1))
        partial.replace(path)

    def saved(self, recording: Recording) -> ValueCount | None:
        """Read the saved count while it still fits the recording, the description and this reader.

        Returns:
            The count, or None when it is missing or out of date.
        """
        path = recording.folder / "coverage" / self.FILE
        if not path.exists() or path.stat().st_mtime < recording.last_change:
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        tests = {record.test.id for record in recording.records_for_coverage()}
        fits = (raw.get("reader"), raw.get("spec_sha256"), set(raw.get("tests", {})))
        if fits != (self.READER, self._spec_sha256, tests):
            return None
        per_test = {
            JavaTest.from_id(test): CoverageSet(CoverageItem(Criterion.PARAMETER_VALUE, key) for key in keys)
            for test, keys in raw["tests"].items()
        }
        return ValueCount(per_test, raw["documented"], raw["unsplit"])

    @staticmethod
    def extend(coverage: SuiteCoverage, count: ValueCount) -> SuiteCoverage:
        """Add the parameter value items of every test to RESTCov's coverage.

        Returns:
            The coverage under all eight criteria.
        """
        per_test = {test: items | count.per_test.get(test, CoverageSet()) for test, items in coverage.per_test.items()}
        totals = {**coverage.totals, Criterion.PARAMETER_VALUE.value: count.documented}
        return SuiteCoverage(per_test, CoverageSet.union([coverage.full, *per_test.values()]), totals)
