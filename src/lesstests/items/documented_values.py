"""The closed sets of values that an API description documents, and which of them a request sends."""

import json
import re
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.etree import ElementTree

from lesstests.traffic.body_fields import BodyFields, JsonFields
from lesstests.traffic.http_exchange import HttpRequest
from lesstests.traffic.openapi import ApiDescription, ApiOperation


class SentValues:
    """The names and values one request sends, by the place they are in."""

    def __init__(self, request: HttpRequest, path: str, operation: ApiOperation) -> None:
        """Read every place. `path` is the request path without the prefix of the server."""
        kind = request.header("Content-Type").lower()
        names = re.findall(r"\{([^/}]+)\}", operation.path)
        found = operation.pattern.fullmatch(path)

        # A blank query value is dropped, as RESTCov does.
        self.texts: dict[str, list[tuple[str, str]]] = {
            "query": parse_qsl(urlsplit(request.target).query),
            "header": [(name.lower(), value.strip()) for name, value in request.headers],
            "path": list(zip(names, map(unquote, found.groups()), strict=True)) if found else [],
            "form": parse_qsl(request.body.decode(errors="replace")) if "x-www-form-urlencoded" in kind else [],
            "xml": [],
        }
        self.json = [(name.removeprefix("."), value) for name, value in JsonFields.leaves(request.json)]
        if "xml" in kind:
            with suppress(ElementTree.ParseError):
                self.texts["xml"] = list(BodyFields.xml(ElementTree.fromstring(request.body)))


@dataclass(frozen=True, slots=True)
class DocumentedValue:
    """One value of an enum or a boolean, such as `sold` for the query parameter `status`.

    A body field is named by its path, like `tags[].name`. `separator` splits a list that is sent as one text.
    """

    location: str
    name: str
    value: Any
    separator: str | None = None

    @property
    def text(self) -> str:
        """The value as it looks in a URL."""
        return self.value if isinstance(self.value, str) else json.dumps(self.value)

    def is_sent(self, sent: SentValues) -> bool:
        """Look for the value in a request.

        Returns:
            True when the request sends it.
        """
        if self.location != "body":
            return any(name == self.name and self._is_text(text) for name, text in sent.texts[self.location])

        # In JSON the text "true" is not the boolean, and Python calls 1 and True equal. XML has only text.
        boolean, tag = isinstance(self.value, bool), self.name.replace("[]", "")
        return any(
            name == self.name and value == self.value and isinstance(value, bool) == boolean
            for name, value in sent.json
        ) or any(name == tag and self._is_text(text) for name, text in sent.texts["xml"])

    def _is_text(self, text: str) -> bool:
        parts = [part.strip() for part in text.split(self.separator)] if self.separator else [text]
        return self.text in ([part.lower() for part in parts] if isinstance(self.value, bool) else parts)


class DocumentedValues:
    """Finds every parameter and body field of an operation that has a closed set of values."""

    # How Swagger 2 `collectionFormat` and OpenAPI 3 `style` join a list. Every other name means a comma.
    SEPARATORS: ClassVar = {"ssv": " ", "spaceDelimited": " ", "tsv": "\t", "pipes": "|", "pipeDelimited": "|"}

    def __init__(self, api: ApiDescription) -> None:
        """Keep the description."""
        self._api = api
        self._swagger = "swagger" in api.document

    def of(self, raw: dict[str, Any]) -> Iterator[DocumentedValue]:
        """Read one operation.

        Yields:
            Each value of each closed set.
        """
        for parameter in raw["parameters"]:
            place = {"formData": "form"}.get(parameter["in"], parameter["in"])
            if place == "body":
                yield from self._fields("body", parameter.get("schema"))
            elif place in {"query", "header", "path", "form"}:
                name = parameter["name"].lower() if place == "header" else parameter["name"]

                # A Swagger 2 parameter is its own schema.
                for path, value in self._walk(parameter if self._swagger else parameter.get("schema")):
                    if path in {"", "[]"}:
                        yield DocumentedValue(place, name, value, self._separator(parameter) if path else None)
        for media, content in (self._api.resolve(raw.get("requestBody") or {}).get("content") or {}).items():
            if "json" in media or "x-www-form-urlencoded" in media:
                yield from self._fields("body" if "json" in media else "form", content.get("schema"))

    def _fields(self, location: str, schema: Any) -> Iterator[DocumentedValue]:
        return (DocumentedValue(location, path.removeprefix("."), value) for path, value in self._walk(schema))

    def _separator(self, parameter: dict[str, Any]) -> str | None:
        """Find how a list is sent.

        Returns:
            The separator, or None when every entry has its own key.
        """
        if self._swagger:
            style = parameter.get("collectionFormat", "csv")
            repeated = style == "multi"
        else:
            style = parameter.get("style", "form" if parameter["in"] == "query" else "simple")
            repeated = style == "form" and parameter.get("explode", True)
        return None if repeated else self.SEPARATORS.get(style, ",")

    def _walk(self, schema: Any, path: str = "", above: frozenset[int] = frozenset()) -> Iterator[tuple[str, Any]]:
        """Visit a schema and all schemas in it. A schema inside itself is visited once.

        Yields:
            The path of a field, like `.tags[].name`, with one of its values.
        """
        schema = self._api.resolve(schema)
        if not isinstance(schema, dict) or id(schema) in above:
            return
        above |= {id(schema)}
        if values := schema.get("enum") or ([schema["const"]] if "const" in schema else []):
            yield from ((path, value) for value in values)
        elif "boolean" in (schema.get("type") or ()):
            yield from ((path, True), (path, False))
        for branch in (part for key in ("allOf", "oneOf", "anyOf") for part in schema.get(key) or ()):
            yield from self._walk(branch, path, above)
        for name, field in (schema.get("properties") or {}).items():
            yield from self._walk(field, f"{path}.{name}", above)
        if "items" in schema:
            yield from self._walk(schema["items"], f"{path}[]", above)
