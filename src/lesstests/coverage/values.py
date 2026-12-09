"""The eighth criterion, parameter value coverage, which RESTCov does not count.

It follows Martin-Lopez, Segura and Ruiz-Cortes (A-TEST 2019). Only parameters with a closed set of values count,
which means an enum or a boolean. One item is one value of one parameter of one operation, sent by a request.
"""

import gzip
import json
import re
import zlib
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self
from urllib.parse import parse_qsl, unquote, urlsplit

from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.http.api import ApiDescription
from lesstests.http.exchange import Exchange, HttpRequest
from lesstests.record.recording import RecordedTest, Recording

_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")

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
        key = f"{operation} {self.location}:{self.name}={self.text_of(value)}"
        return CoverageItem(Criterion.PARAMETER_VALUE, key)

    def sent(self, request: "SentRequest") -> Iterator[Any]:
        """Find the documented values the request sends for this parameter.

        Yields:
            Each documented value the request holds.
        """
        if self.location == "body":
            for found in request.leaves.get(self.name, []):
                yield from (value for value in self.values if self._same_json(value, found))
            return
        for text in request.texts(self.location, self.name):
            for part in text.split(self.separator) if self.separator else [text]:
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
        names = re.findall(r"\{([^/}]+)\}", template)
        pattern = "^" + re.sub(r"\{[^/]+\}", "([^/]+)", template) + "$"
        found = re.match(pattern, path)
        self._path = list(zip(names, map(unquote, found.groups()), strict=True)) if found else []
        data = self._unpacked(request.body.data)
        content_type = (request.headers.get("content-type") or "").lower()
        form = "x-www-form-urlencoded" in content_type
        self._form = parse_qsl(data.decode("utf-8", "replace")) if form else []
        self.leaves: dict[str, list[Any]] = {}
        if data and not form:
            with suppress(ValueError, RecursionError):
                self._walk(json.loads(data), "")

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
                self._walk(entry, f"{path}.{key}" if path else str(key))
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
                if method.lower() not in _METHODS or not isinstance(operation, dict):
                    continue
                parameters = self._parameters(item.get("parameters")) | self._parameters(operation.get("parameters"))
                domains = [domain for parameter in parameters.values() for domain in self._parameter(parameter)]
                domains += self._request_body(operation.get("requestBody"))
                if domains:
                    found[f"{method.upper()} {path}"] = domains
        return found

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
        schema = parameter if self._swagger else self._resolve(parameter.get("schema"), frozenset())[0]
        if not isinstance(schema, dict):
            return []
        name = parameter["name"].lower() if location == "header" else parameter["name"]
        if schema.get("type") == "array":
            items, _ = self._resolve(schema.get("items"), frozenset())
            values = self._closed(items)
            return [ValueDomain(location, name, values, self._separator(location, parameter))] if values else []
        values = self._closed(schema)
        return [ValueDomain(location, name, values)] if values else []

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
        merged: dict[str, dict[str, Any]] = {}
        for path, values in self._walk(schema, "", frozenset()):
            entries = merged.setdefault(path, {})
            entries.update({json.dumps(value): value for value in values})
        return [ValueDomain(location, path, tuple(values.values())) for path, values in merged.items()]

    def _walk(self, schema: Any, path: str, seen: frozenset[str]) -> Iterator[tuple[str, tuple[Any, ...]]]:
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
                yield from self._walk(branch, path, seen)
        for name, field in (schema.get("properties") or {}).items():
            yield from self._walk(field, f"{path}.{name}" if path else name, seen)
        if "items" in schema:
            yield from self._walk(schema["items"], path + "[]", seen)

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
        return (True, False) if schema.get("type") == "boolean" else ()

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


class ParameterValues:
    """Counts the parameter value items each test reaches."""

    def __init__(self, api: ApiDescription, domains: dict[str, list[ValueDomain]]) -> None:
        """Keep the operations and their closed sets."""
        self._api = api
        self._domains = domains

    @classmethod
    def load(cls, spec: Path, base_path: str | None = None) -> Self:
        """Read an API description.

        Returns:
            The counter.
        """
        return cls(ApiDescription.load(spec, base_path), DomainReader(ApiDescription.document(spec)).operations())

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

    def items(self, exchanges: Iterable[Exchange]) -> CoverageSet:
        """Collect the items some exchanges reach.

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
            found |= {domain.item(operation.name, value) for domain in domains for value in domain.sent(sent)}
        return CoverageSet(found)

    def extend(self, coverage: SuiteCoverage, records: Iterable[RecordedTest]) -> SuiteCoverage:
        """Add the parameter value items of every test to RESTCov's coverage.

        Returns:
            The coverage under all eight criteria.
        """
        per_test = dict(coverage.per_test)
        for record in records:
            per_test[record.test] = per_test.get(record.test, CoverageSet()) | self.items(record.exchanges)
        totals = {**coverage.totals, Criterion.PARAMETER_VALUE.value: self.documented}
        return SuiteCoverage(per_test, CoverageSet.union([coverage.full, *per_test.values()]), totals)
