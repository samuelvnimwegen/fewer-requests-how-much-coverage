"""What an API description promises for one operation: statuses, parameters, security keys and answer shapes."""

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Self
from urllib.parse import parse_qsl, unquote, urlsplit

from lesstests.http.exchange import Headers, HttpRequest


@dataclass(frozen=True, slots=True)
class Sent:
    """The parts of one request that a description speaks about."""

    query: dict[str, list[str]]
    headers: Headers
    path: dict[str, str]
    body: Any
    has_body: bool

    @classmethod
    def of(cls, request: HttpRequest, template: str, path: str) -> Self:
        """Read a request. `path` is the request path with the server prefix stripped.

        Returns:
            The query values, headers, path values and JSON body of the request.
        """
        query: dict[str, list[str]] = {}
        for name, value in parse_qsl(urlsplit(request.target).query, keep_blank_values=True):
            query.setdefault(name, []).append(value)
        pairs = zip(template.split("/"), path.split("/"), strict=False)
        values = {name[1:-1]: unquote(value) for name, value in pairs if name.startswith("{")}
        body = request.body.json(request.headers)
        return cls(query, request.headers, values, body, bool(request.body.data))


@dataclass(frozen=True, slots=True)
class Key:
    """One way to send a security key, like the header `api_key`."""

    location: str
    name: str

    def sent(self, request: Sent) -> bool:
        """Check whether a request carries the key. Only its presence counts, not its value.

        Returns:
            True when the key is there.
        """
        if self.location == "query":
            return self.name in request.query
        if self.location == "cookie":
            cookies = (request.headers.get("Cookie") or "").split(";")
            return any(cookie.strip().startswith(self.name + "=") for cookie in cookies)
        return request.headers.get(self.name) is not None


@dataclass(frozen=True, slots=True)
class Param:
    """One documented parameter with what the description demands of it."""

    location: str
    name: str
    required: bool = False
    listed: tuple[str, ...] = ()
    split: bool = False

    def values(self, request: Sent) -> list[str] | None:
        """Read the values a request sent for this parameter. Form fields are not read and count as sent.

        Returns:
            The values, or None when the request lacks the parameter.
        """
        if self.location == "query":
            found = request.query.get(self.name)
            return [part for value in found for part in value.split(",")] if found and self.split else found
        if self.location == "header":
            found = [value for key, value in request.headers.pairs if key.lower() == self.name.lower()]
            return found or None
        if self.location == "path":
            return [request.path[self.name]] if self.name in request.path else None
        if self.location == "body":
            return [] if request.has_body else None
        return []


class Schemas:
    """Follows the local references of one document and checks a JSON value against a schema.

    The check knows `type`, `nullable`, `enum`, `properties`, `required`, `additionalProperties`, `items`, `allOf`,
    `anyOf`, `oneOf` and the size limits. It skips `format`, `pattern` and `uniqueItems`.
    """

    DEPTH = 40
    _TYPES: ClassVar[dict[str, tuple[type, ...]]] = {
        "string": (str,),
        "integer": (int,),
        "number": (int, float),
        "boolean": (bool,),
        "array": (list,),
        "object": (dict,),
    }

    def __init__(self, document: Mapping[str, Any] | None = None) -> None:
        """Keep the document the references point into."""
        self.document = document or {}

    def resolve(self, node: Any) -> dict[str, Any]:
        """Follow `$ref`s to the document.

        Returns:
            The schema the node stands for, empty when it cannot be read.
        """
        for _ in range(self.DEPTH):
            reference = node.get("$ref") if isinstance(node, dict) else None
            if not isinstance(reference, str) or not reference.startswith("#/"):
                break
            node = self.document
            for key in reference[2:].split("/"):
                node = node.get(key.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
        return node if isinstance(node, dict) else {}

    def faults(self, value: Any, schema: Any, depth: int = 0) -> Iterator[str]:
        """Check a value against a schema.

        Yields:
            `listed` for a value outside an `enum`, `shape` for any other break.
        """
        schema = self.resolve(schema)
        if not schema or depth > self.DEPTH:
            return
        for part in schema.get("allOf") or []:
            yield from self.faults(value, part, depth + 1)
        for key in ("anyOf", "oneOf"):
            if schema.get(key) and all(list(self.faults(value, part, depth + 1)) for part in schema[key]):
                yield "shape"
        if value is None:
            if schema.get("type") and not (schema.get("nullable") or schema.get("x-nullable")):
                yield "shape"
            return
        if "enum" in schema and value not in schema["enum"]:
            yield "listed"
        if not self._typed(value, schema.get("type")):
            yield "shape"
            return
        if self._outside(value, schema):
            yield "shape"
        if isinstance(value, list):
            for item in value:
                yield from self.faults(item, schema.get("items"), depth + 1)
        if isinstance(value, dict):
            yield from self._members(value, schema, depth)

    def _members(self, value: dict[str, Any], schema: dict[str, Any], depth: int) -> Iterator[str]:
        properties = schema.get("properties") or {}
        if any(name not in value for name in schema.get("required") or []):
            yield "shape"
        extra = schema.get("additionalProperties", True)
        for name, member in value.items():
            if name in properties:
                yield from self.faults(member, properties[name], depth + 1)
            elif extra is False:
                yield "shape"
            elif isinstance(extra, dict):
                yield from self.faults(member, extra, depth + 1)

    def _typed(self, value: Any, kind: Any) -> bool:
        """Check the JSON type. A bool is no number, and a whole float counts as an integer.

        Returns:
            True when the value has one of the named types, or no type is named.
        """
        kinds = [kind] if isinstance(kind, str) else [k for k in kind or [] if k != "null"]
        if not kinds:
            return True
        if isinstance(value, bool):
            return "boolean" in kinds
        if isinstance(value, float) and value.is_integer() and "integer" in kinds:
            return True
        return any(isinstance(value, self._TYPES.get(name, ())) for name in kinds)

    @staticmethod
    def _outside(value: Any, schema: dict[str, Any]) -> bool:
        """Check the size limits of a number, a string, a list or an object.

        Returns:
            True when the value breaks one.
        """
        size = value if isinstance(value, (int, float)) else len(value) if isinstance(value, (str, list, dict)) else 0
        low = {int: "minimum", float: "minimum", str: "minLength", list: "minItems", dict: "minProperties"}
        high = {int: "maximum", float: "maximum", str: "maxLength", list: "maxItems", dict: "maxProperties"}
        lowest, highest = schema.get(low.get(type(value), "")), schema.get(high.get(type(value), ""))
        return (isinstance(lowest, (int, float)) and size < lowest) or (
            isinstance(highest, (int, float)) and size > highest
        )


@dataclass(frozen=True, slots=True)
class Contract:
    """The promises of one operation. `keys` lists the ways to send a key, and any one of them is enough."""

    statuses: frozenset[str] = frozenset()
    parameters: tuple[Param, ...] = ()
    keys: tuple[tuple[Key, ...], ...] = ()
    answers: Mapping[str, Any] = field(default_factory=dict)
    body: Any = None
    schemas: Schemas = field(default_factory=Schemas, compare=False)

    def listed(self, status: int) -> str | None:
        """Find the answer entry that covers a status: the status itself, its class like `2XX`, or `default`.

        Returns:
            The entry, or None when the description does not list the status.
        """
        for key in (str(status), f"{status // 100}XX", f"{status // 100}xx", "default"):
            if key in self.statuses:
                return key
        return None


class ContractReader:
    """Reads the contract of each operation of one parsed OpenAPI 3 or Swagger 2 document."""

    def __init__(self, document: dict[str, Any]) -> None:
        """Keep the document and read its security schemes."""
        self._document = document
        self._schemas = Schemas(document)
        self._swagger = "swagger" in document
        schemes = document.get("securityDefinitions") if self._swagger else None
        schemes = schemes or (document.get("components") or {}).get("securitySchemes") or {}
        self._keys = {name: self._key(self._schemas.resolve(scheme)) for name, scheme in schemes.items()}

    @staticmethod
    def _key(scheme: dict[str, Any]) -> Key:
        """Turn a security scheme into the place its key travels. Every scheme but `apiKey` uses `Authorization`.

        Returns:
            The key.
        """
        if scheme.get("type") == "apiKey":
            return Key(scheme.get("in", "header"), scheme.get("name", ""))
        return Key("header", "Authorization")

    def read(self, item: dict[str, Any], operation: dict[str, Any]) -> Contract:
        """Read one operation of a path item.

        Returns:
            Its contract.
        """
        raw = [*(item.get("parameters") or []), *(operation.get("parameters") or [])]
        resolved = [self._schemas.resolve(parameter) for parameter in raw]

        # An operation parameter replaces a path parameter with the same place and name.
        own = {(p.get("in"), p.get("name")): p for p in resolved if p.get("in") and p.get("name")}
        parameters = [self._param(raw) for raw in own.values()]
        body = next((p.get("schema") for p in own.values() if p.get("in") == "body"), None)
        request = self._schemas.resolve(operation.get("requestBody"))
        if request:
            parameters.append(Param("body", "body", bool(request.get("required"))))
            body = self._json_schema(request.get("content"))
        answers = {str(status): self._answer(raw) for status, raw in (operation.get("responses") or {}).items()}
        security = operation.get("security", self._document.get("security")) or []
        keys = tuple(tuple(self._keys.get(name, Key("header", "Authorization")) for name in alt) for alt in security)
        return Contract(frozenset(answers), tuple(parameters), keys, answers, body, self._schemas)

    def _param(self, raw: dict[str, Any]) -> Param:
        """Read a parameter. Swagger 2 puts its type on the parameter, OpenAPI 3 in its schema.

        Returns:
            The parameter.
        """
        schema = raw if self._swagger else self._schemas.resolve(raw.get("schema"))
        many = schema.get("type") == "array"
        values = self._schemas.resolve(schema.get("items")).get("enum") if many else schema.get("enum")
        listed = tuple(value if isinstance(value, str) else json.dumps(value) for value in values or [])
        if self._swagger:
            split = many and raw.get("collectionFormat", "csv") != "multi"
        else:
            split = many and raw.get("explode", raw.get("style", "form") == "form") is False
        return Param(raw["in"], raw["name"], bool(raw.get("required")) or raw["in"] == "path", listed, split)

    def _answer(self, raw: Any) -> Any:
        """Find the schema of one documented answer.

        Returns:
            The schema, or None when the answer has none.
        """
        answer = self._schemas.resolve(raw)
        return answer.get("schema") if self._swagger else self._json_schema(answer.get("content"))

    def _json_schema(self, content: Any) -> Any:
        """Pick the schema of the JSON media type, or of the first one when none is JSON.

        Returns:
            The schema, or None.
        """
        media = content if isinstance(content, dict) else {}
        chosen = next((value for name, value in media.items() if "json" in name), next(iter(media.values()), None))
        return chosen.get("schema") if isinstance(chosen, dict) else None
