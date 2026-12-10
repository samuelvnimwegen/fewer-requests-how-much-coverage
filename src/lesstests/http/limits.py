"""Reads the limits an API description gives to a parameter or to a field of a JSON request body."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from lesstests.http.api import ApiDescription, Operation

type FieldPath = tuple[str | int, ...]

KINDS = ("integer", "number", "string", "boolean")


@dataclass(frozen=True, slots=True)
class Limits:
    """What a description says about one value, like an integer from 1 to 10.

    `kind` is `integer`, `number`, `string` or `boolean`, or empty when the description names none of them.
    """

    kind: str = ""
    lowest: float | None = None
    highest: float | None = None
    shortest: int | None = None
    longest: int | None = None
    listed: tuple[Any, ...] = ()
    required: bool = False

    @property
    def bounded(self) -> bool:
        """Whether the description gives at least one limit, so the fallback values are not needed."""
        return bool(self.listed) or any(
            limit is not None for limit in (self.lowest, self.highest, self.shortest, self.longest)
        )

    @classmethod
    def of(cls, schema: dict[str, Any], required: bool = False) -> Self:
        """Read the limits of one schema. A list schema gives the limits of its items.

        Returns:
            The limits.
        """
        if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
            schema = schema["items"]
        kind = schema.get("type")
        if isinstance(kind, list):
            # OpenAPI 3.1 writes a value that may be null as `["string", "null"]`.
            kind = next((name for name in kind if name != "null"), "")
        kind = kind if kind in KINDS else ""
        step = 1 if kind == "integer" else 0
        return cls(
            kind,
            cls._bound(schema, "minimum", "exclusiveMinimum", step),
            cls._bound(schema, "maximum", "exclusiveMaximum", -step),
            schema.get("minLength"),
            schema.get("maxLength"),
            tuple(schema.get("enum") or ()),
            required,
        )

    @staticmethod
    def _bound(schema: dict[str, Any], name: str, exclusive: str, step: int) -> float | None:
        """Read a lowest or highest value. An exclusive limit of an integer moves one step inside.

        Returns:
            The limit, or None when there is none.
        """
        limit, flag = schema.get(name), schema.get(exclusive)

        # OpenAPI 3.1 gives the exclusive limit as a number of its own, older versions as a flag next to the limit.
        if isinstance(flag, (int, float)) and not isinstance(flag, bool):
            limit, flag = flag, True
        if not isinstance(limit, (int, float)) or isinstance(limit, bool):
            return None
        return limit + step if flag else limit


class _Schemas:
    """Follows the references and the nesting of the schemas in one parsed document."""

    DEPTH = 20

    def __init__(self, document: dict[str, Any]) -> None:
        """Keep the document."""
        self._document = document

    def resolve(self, node: Any) -> dict[str, Any]:
        """Follow local `$ref`s and join the parts of an `allOf`.

        Returns:
            The schema or parameter the node stands for, empty when it cannot be read.
        """
        for _ in range(self.DEPTH):
            if not isinstance(node, dict):
                return {}
            reference = node.get("$ref")
            if not isinstance(reference, str) or not reference.startswith("#/"):
                break
            node = self._document
            for key in reference[2:].split("/"):
                node = node.get(key.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            return {}
        if isinstance(node.get("allOf"), list):
            return self._joined(node)
        return node

    def _joined(self, node: dict[str, Any]) -> dict[str, Any]:
        joined: dict[str, Any] = {key: value for key, value in node.items() if key != "allOf"}
        properties: dict[str, Any] = dict(joined.get("properties") or {})
        required: list[str] = list(joined.get("required") or [])
        for part in node["allOf"]:
            resolved = self.resolve(part)
            properties.update(resolved.get("properties") or {})
            required += resolved.get("required") or []
            joined.update({key: value for key, value in resolved.items() if key not in ("properties", "required")})
        return {**joined, "properties": properties, "required": required}

    def with_items(self, schema: dict[str, Any]) -> dict[str, Any]:
        """Resolve the items of a list schema, so `Limits.of` can read them behind a `$ref`.

        Returns:
            The schema, with its items resolved when it is a list.
        """
        if schema.get("type") == "array" and "items" in schema:
            return {**schema, "items": self.resolve(schema["items"])}
        return schema

    def child(self, schema: dict[str, Any], key: str | int) -> tuple[dict[str, Any], bool]:
        """Step into a member of an object or an item of a list.

        Returns:
            The schema of the child, empty when it is not documented, and whether the parent requires it.
        """
        if isinstance(key, int):
            return self.resolve(schema.get("items")), False
        properties = schema.get("properties")
        child = properties.get(key) if isinstance(properties, dict) else None
        return self.resolve(child), key in (schema.get("required") or [])


class ApiLimits:
    """The limits of every parameter and JSON body field that an OpenAPI 3 or Swagger 2 document describes."""

    def __init__(self, document: dict[str, Any]) -> None:
        """Keep the parsed document."""
        self._document = document
        self._schemas = _Schemas(document)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a JSON or YAML document.

        Returns:
            The limits of the API.
        """
        return cls(ApiDescription.document(path))

    def parameter(self, operation: Operation, location: str, name: str) -> Limits | None:
        """Find the limits of a query, path or header parameter.

        Returns:
            The limits, or None when the operation does not document the parameter.
        """
        # HTTP header names ignore case.
        fold = str.lower if location == "header" else str
        for parameter in self._parameters(operation):
            if parameter.get("in") == location and fold(str(parameter.get("name"))) == fold(name):
                # Swagger 2 writes the limits on the parameter itself, OpenAPI 3 in its schema.
                schema = self._schemas.resolve(parameter["schema"]) if "schema" in parameter else parameter
                return Limits.of(self._schemas.with_items(schema), bool(parameter.get("required")))
        return None

    def field(self, operation: Operation, path: FieldPath) -> Limits | None:
        """Find the limits of one value in the JSON request body, like `("category", "id")` or `(0, "username")`.

        Returns:
            The limits, or None when the description does not hold the field.
        """
        schema, required = self._body(operation), False
        for key in path:
            if not schema:
                return None
            schema, required = self._schemas.child(schema, key)
        return Limits.of(self._schemas.with_items(schema), required) if schema else None

    def _operation(self, operation: Operation) -> tuple[dict[str, Any], dict[str, Any]]:
        item = (self._document.get("paths") or {}).get(operation.path)
        item = item if isinstance(item, dict) else {}
        own = item.get(operation.method.lower())
        return item, own if isinstance(own, dict) else {}

    def _parameters(self, operation: Operation) -> list[dict[str, Any]]:
        """The parameters of the operation first, then the ones its path shares.

        Returns:
            The resolved parameters.
        """
        item, own = self._operation(operation)
        raw = [*(own.get("parameters") or []), *(item.get("parameters") or [])]
        return [resolved for resolved in map(self._schemas.resolve, raw) if resolved]

    def _body(self, operation: Operation) -> dict[str, Any]:
        """Find the schema of the JSON request body.

        Returns:
            The schema, empty when the operation documents no JSON body.
        """
        for parameter in self._parameters(operation):
            if parameter.get("in") == "body":
                return self._schemas.resolve(parameter.get("schema"))
        content = self._schemas.resolve(self._operation(operation)[1].get("requestBody")).get("content")
        for media, described in (content if isinstance(content, dict) else {}).items():
            if "json" in media and isinstance(described, dict):
                return self._schemas.resolve(described.get("schema"))
        return {}
