"""Read the limits of one request value from Swagger 2 or OpenAPI 3."""

import json
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any, Self
from urllib.parse import unquote

import yaml

from lesstests.api_traffic.api_specification import Operation

type FieldPath = tuple[str | int, ...]
type Schema = dict[str, Any]
KINDS = ("integer", "number", "string", "boolean")


class _Loader(yaml.SafeLoader):
    """Mark decimal literals that would change value on the way to the wire."""

    @staticmethod
    def number(text: str) -> float | None:
        try:
            value = float(text)
            if math.isfinite(value) and Decimal(str(value)) == Decimal(text):
                return value
        except (ValueError, ArithmeticError):
            pass
        return None


_Loader.add_constructor("tag:yaml.org,2002:float", lambda loader, node: _Loader.number(node.value))


@dataclass(frozen=True, slots=True)
class Limits:
    """The intersection of the limits on one scalar or a reason to skip it."""

    kind: str = ""
    lowest: float | None = None
    highest: float | None = None
    shortest: int | None = None
    longest: int | None = None
    listed: tuple[Any, ...] = ()
    required: bool = False
    open_low: bool = False
    open_high: bool = False
    multiple: Fraction | None = None
    skip: str = ""
    calendar: str = ""

    @property
    def bounded(self) -> bool:
        """Whether the description gives a limit."""
        return bool(self.listed or self.multiple) or any(
            limit is not None for limit in (self.lowest, self.highest, self.shortest, self.longest)
        )

    @classmethod
    def of(cls, schema: Schema, required: bool = False) -> Self:
        """Read a single schema, including the items of a list.

        Returns:
            The limits, with a reason when the schema is unsupported.
        """
        return cls._read(_Schemas({}), schema, (), required)

    @classmethod
    def _read(cls, reader: "_Schemas", schema: Any, path: FieldPath, required: bool, allow_list: bool = True) -> Self:
        try:
            parts = reader.parts(schema)
            for key in path:
                parts, required = reader.child(parts, key)
            if any(part.get("type") == "array" for part in parts):
                if not allow_list:
                    return cls(skip="cannot replace a whole array with one item")
                parts, _ = reader.child(parts, 0)
                if not parts:
                    return cls(skip="missing item schema")
            return cls._intersect(parts, required)
        except ValueError as error:
            if str(error) in ("unique items", "pattern", "oneOf", "anyOf"):
                return cls(skip=str(error))
            return cls(skip="unsupported or unresolved schema")
        except (TypeError, ArithmeticError, RecursionError):
            return cls(skip="unsupported or unresolved schema")

    @classmethod
    def _intersect(cls, parts: list[Schema], required: bool) -> Self:
        types = set()
        choices: list[list[Any]] = []
        steps: list[Fraction] = []
        calendar = ""
        for part in tuple(parts):
            kind = part.get("type")
            if isinstance(kind, list):
                names = set(kind) - {"null"}
                if len(names) != 1:
                    return cls(skip="ambiguous type")
                kind = names.pop()
            if kind is not None:
                types.add(kind)
            fmt = part.get("format")
            if fmt in ("float", "double"):
                types.add("number")
            elif fmt in ("date", "date-time"):
                if calendar and calendar != fmt:
                    return cls(skip="conflicting date formats")
                calendar = fmt
                types.add("string")
            elif fmt is not None:
                if fmt not in ("int32", "int64"):
                    return cls(skip="unsupported format")
                bits = int(part["format"][3:])
                parts.append({"minimum": -(2 ** (bits - 1)), "maximum": 2 ** (bits - 1) - 1})
                types.add("integer")
            if "enum" in part:
                choices.append(part["enum"])
            if "const" in part:
                choices.append([part["const"]])
            if "multipleOf" in part:
                step = Fraction(str(part["multipleOf"]))
                if step <= 0:
                    return cls(skip="invalid multiple")
                steps.append(step)
        if "integer" in types:
            types.discard("number")
        if len(types) > 1 or types.difference(KINDS):
            return cls(skip="incompatible types")
        kind = next(iter(types), "")
        listed = ()
        if choices:
            listed = tuple(
                value
                for value in choices[0]
                if type(value) in (str, bool, int, float)
                and all(
                    any(isinstance(value, bool) == isinstance(v, bool) and value == v for v in group)
                    for group in choices[1:]
                )
            )
            if not listed:
                return cls(skip="no common nonnull scalar")
        lowest, open_low = cls._bound(parts, "minimum", 1, kind)
        highest, open_high = cls._bound(parts, "maximum", -1, kind)
        shortest = max((p["minLength"] for p in parts if "minLength" in p), default=None)
        longest = min((p["maxLength"] for p in parts if "maxLength" in p), default=None)
        if any(type(n) is not int or n < 0 for n in (shortest, longest) if n is not None):
            return cls(skip="invalid length")
        multiple = None
        if steps:
            multiple = Fraction(math.lcm(*(n.numerator for n in steps)), math.gcd(*(n.denominator for n in steps)))
        return cls(
            kind, lowest, highest, shortest, longest, listed, required, open_low, open_high, multiple, calendar=calendar
        )

    @staticmethod
    def _bound(parts: list[Schema], key: str, sign: int, kind: str) -> tuple[float | None, bool]:
        bounds = []
        for part in parts:
            flag = part.get("exclusive" + key.capitalize(), False)
            if key in part and type(part[key]) not in (int, float):
                raise ValueError
            if type(flag) not in (int, float, bool):
                raise ValueError
            if not isinstance(flag, bool):
                bounds.append((sign * flag, True))
                flag = False
            if key in part:
                bounds.append((sign * part[key], flag))
        if any(isinstance(n, float) and not math.isfinite(n) for n, _ in bounds):
            raise ValueError
        if not bounds:
            return None, False
        bound, exclusive = max(bounds, key=lambda pair: (Fraction(str(pair[0])), pair[1]))
        if kind == "integer":
            bound = Fraction(str(bound))
            return sign * (math.floor(bound) + 1 if exclusive else math.ceil(bound)), False
        return sign * bound, exclusive


class _Schemas:
    """Follow references and keep every applicable rule separate until reaching a leaf."""

    UNSUPPORTED = {
        "anyOf",
        "oneOf",
        "not",
        "if",
        "pattern",
        "patternProperties",
        "dependentSchemas",
        "dependencies",
        "unevaluatedProperties",
        "unevaluatedItems",
        "prefixItems",
        "contains",
        "$dynamicRef",
        "$recursiveRef",
        "$id",
        "$schema",
        "contentEncoding",
        "contentMediaType",
    }

    def __init__(self, document: Schema) -> None:
        self.document = document
        self.modern = str(document.get("openapi", "3.1")).startswith("3.1")

    def parts(self, node: Any, depth: int = 0) -> list[Schema]:
        """Expand local references and allOf within a bounded amount of work.

        Returns:
            The constraints at the current location.

        Raises:
            ValueError: If a rule cannot be resolved.
        """
        if depth > 32 or not isinstance(node, dict):
            raise ValueError
        if "$ref" in node:
            ref = node["$ref"]
            if not isinstance(ref, str) or not ref.startswith("#/"):
                raise ValueError
            target: Any = self.document
            for key in unquote(ref[2:]).split("/"):
                target = target.get(key.replace("~1", "/").replace("~0", "~")) if isinstance(target, dict) else None
            parts = self.parts(target, depth + 1)
            if not self.modern:
                return parts
        else:
            parts = []
        if node.get("uniqueItems"):
            raise ValueError("unique items")
        if rules := self.UNSUPPORTED.intersection(node):
            raise ValueError(min(rules))
        if node.get("readOnly"):
            raise ValueError
        if not self.modern and "const" in node:
            raise ValueError
        for part in node.get("allOf", []):
            parts.extend(self.parts(part, depth + 1))
            if len(parts) > 256:
                raise ValueError
        return [*parts, node]

    def child(self, parts: list[Schema], key: str | int) -> tuple[list[Schema], bool]:
        """Step into a property or a list item.

        Returns:
            The rules on the child and whether the property is required.

        Raises:
            ValueError: If the parent restricts whole values or the child is forbidden.
        """
        children = []
        required = False
        for part in parts:
            expected = "array" if isinstance(key, int) else "object"
            kind = part.get("type", expected)
            if not (kind == expected or isinstance(kind, list) and expected in kind):
                raise ValueError
            if "enum" in part or "const" in part:
                raise ValueError
            if isinstance(key, int):
                child = part.get("items", True)
            else:
                required |= key in (part.get("required") or [])
                child = (part.get("properties") or {}).get(key, part.get("additionalProperties", True))
            if child is not True:
                children.extend(self.parts(child))
        return children, required

    def object(self, node: Any) -> Schema:
        """Resolve a parameter or request body reference.

        Returns:
            The parameter or body object.

        Raises:
            ValueError: If the object is missing or invalid.
        """
        if not isinstance(node, dict):
            raise ValueError
        return self.parts(node)[0] if "$ref" in node else node


class ApiLimits:
    """Find the schema of a parameter or a JSON body field."""

    def __init__(self, document: Schema) -> None:
        """Keep the parsed document."""
        self._schemas = _Schemas(document)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read JSON or YAML.

        Returns:
            The limits of the API.
        """
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".json":
            return cls(json.loads(text, parse_float=_Loader.number))
        return cls(yaml.load(text, Loader=_Loader))

    def parameter(self, operation: Operation, location: str, name: str, *, on_wire: bool = False) -> Limits | None:
        """Read a query, path or header parameter.

        Returns:
            The limits or None for an undocumented parameter.
        """
        fold = str.lower if location == "header" else str
        try:
            _, parameters = self._operation(operation)
            for p in parameters:
                if p.get("in") == location and fold(str(p.get("name"))) == fold(name):
                    if "content" in p or p.get("style") not in (None, "simple", "form"):
                        return Limits(skip="unsupported parameter encoding")
                    repeated = (
                        p.get("collectionFormat") == "multi"
                        if "swagger" in self._schemas.document
                        else p.get("style", "form") == "form" and p.get("explode", True)
                    )
                    allow_list = not on_wire or (location == "query" and repeated)
                    return Limits._read(self._schemas, p.get("schema", p), (), bool(p.get("required")), allow_list)
        except (ValueError, TypeError):
            return Limits(skip="unresolved parameter")
        return None

    def field(self, operation: Operation, path: FieldPath, *, on_wire: bool = False) -> Limits | None:
        """Read one JSON body field.

        Returns:
            The limits or None for an undocumented field.
        """
        try:
            own, parameters = self._operation(operation)
            body = next((p for p in parameters if p.get("in") == "body"), None)
            if body is None:
                body = self._schemas.object(own.get("requestBody", {}))
                media = [entry for name, entry in body.get("content", {}).items() if "json" in name.lower()]
                if len(media) > 1:
                    return Limits(skip="ambiguous JSON media type")
                if not media:
                    return None
                schema = media[0].get("schema", {})
            else:
                schema = body.get("schema", {})
            limits = Limits._read(self._schemas, schema, path, bool(body.get("required")), not on_wire)
            return limits if limits != Limits() else None
        except (ValueError, TypeError):
            return Limits(skip="unresolved body")

    def _operation(self, operation: Operation) -> tuple[Schema, list[Schema]]:
        item = self._schemas.document.get("paths", {}).get(operation.path, {})
        own = item.get(operation.method.lower(), {})
        raw = [*own.get("parameters", []), *item.get("parameters", [])]
        return own, [self._schemas.object(node) for node in raw]
