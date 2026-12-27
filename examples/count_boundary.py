"""Count documented query, path and JSON request fields for which a boundary value can be made."""

import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.parameter_constraints import ApiLimits, FieldPath, Limits
from lesstests.boundary.values import ValueDomain
from lesstests.coverage.values import DomainReader


class RequestFields(DomainReader):
    """Enumerate request fields once per operation, using one representative item per list."""

    def _fields_of(self, raw: Any, path: FieldPath, seen: frozenset[str]) -> Iterator[FieldPath]:
        schema, seen = self._resolve(raw, seen)
        if not isinstance(schema, dict) or schema.get("readOnly"):
            return
        for part in schema.get("allOf", []):
            yield from self._fields_of(part, path, seen)
        if fields := schema.get("properties"):
            for name, child in fields.items():
                yield from self._fields_of(child, (*path, name), seen)
        elif "items" in schema:
            yield from self._fields_of(schema["items"], (*path, 0), seen)
        elif schema.get("type") != "object" and "allOf" not in schema:
            yield path

    def slots(self, api: ApiDescription, limits: ApiLimits) -> Iterator[tuple[str, Limits | None]]:
        """Look up limits on request fields. Skip recursive references after their first visit on a path.

        Yields:
            A location and its limits.
        """
        for op in api.operations:
            item = self._document["paths"][op.path]
            own = item[op.method.lower()]
            params = self._parameters(item.get("parameters")) | self._parameters(own.get("parameters"))
            bodies = []
            for (location, name), param in params.items():
                if location == "body":
                    bodies.append(param.get("schema"))
                elif location in ("path", "query"):
                    yield location, limits.parameter(op, location, name, on_wire=True)
            body, _ = self._resolve(own.get("requestBody", {}), frozenset())
            if body:
                bodies.extend(
                    media.get("schema") for name, media in body.get("content", {}).items() if "json" in name.lower()
                )
            for field in {path for body in bodies for path in self._fields_of(body, (), frozenset())}:
                yield "body", limits.field(op, field, on_wire=True)

    @staticmethod
    def outcome(location: str, limits: Limits | None) -> str:
        """Check for a possible edge before looking at any recorded request.

        Returns:
            The outcome or a reason to skip the field.
        """
        if limits and limits.skip:
            return limits.skip
        if not limits or not limits.kind:
            return "no declared scalar"
        domain = ValueDomain.of("abc", limits)
        assert domain
        if location == "path":
            domain = domain.for_path()
        if any(location != "path" or edge.value not in ("", ".", "..") for edge in domain.edges()):
            return "edges"
        return "no usable edge"


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        spec = Path(arg)
        reader = RequestFields(ApiDescription.document(spec))
        fields = reader.slots(ApiDescription.load(spec), ApiLimits.load(spec))
        counts = Counter(reader.outcome(location, limits) for location, limits in fields)
        print(spec.name, counts.total(), dict(sorted(counts.items())))
