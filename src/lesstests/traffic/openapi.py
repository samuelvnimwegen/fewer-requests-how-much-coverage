"""Reads an OpenAPI 3 or Swagger 2 description and names the operation of a request, as RESTCov does."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

import yaml

from lesstests.traffic.http_exchange import HttpRequest


@dataclass(frozen=True, slots=True)
class ApiOperation:
    """One documented operation, such as `GET /pets/{id}`, with its raw description."""

    method: str
    path: str
    pattern: re.Pattern[str] = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        """Match literal text and capture each path parameter."""
        parts = re.split(r"\{[^/}]+\}", self.path)
        object.__setattr__(self, "pattern", re.compile("([^/]+)".join(map(re.escape, parts))))

    @property
    def name(self) -> str:
        """The method and the path template."""
        return f"{self.method} {self.path}"


class ApiDescription:
    """The documented operations of an API and the path prefixes of its servers."""

    METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"})

    def __init__(self, document: dict[str, Any], base_path: str = "") -> None:
        """Read the operations. `base_path` is one more prefix to strip."""
        self.document = document
        servers = [urlsplit(server.get("url", "")).path for server in document.get("servers") or []]
        prefixes = [document.get("basePath") or "", *servers, base_path]
        self._prefixes = sorted({prefix.rstrip("/") for prefix in prefixes} - {""}, key=len, reverse=True)
        self.operations = dict(self._read())
        self._routes = sorted(self.operations, key=lambda operation: operation.path.count("{"))

    @classmethod
    def load(cls, path: Path, base_path: str = "") -> Self:
        """Read a JSON or YAML file.

        Returns:
            The description.

        Raises:
            ValueError: If the file holds no JSON or YAML.
        """
        text = path.read_text(encoding="utf-8")

        # The C parser is seven times faster, but PyYAML can be built without it.
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        try:
            return cls(json.loads(text) if path.suffix == ".json" else yaml.load(text, loader), base_path)
        except (ValueError, yaml.YAMLError) as error:
            raise ValueError(f"{path} is not a JSON or YAML file: {error}") from error

    def _read(self) -> Iterator[tuple[ApiOperation, dict[str, Any]]]:
        """Walk the documented paths. Parameters of a path count for each of its operations, without any `$ref`.

        Yields:
            An operation and its description.
        """
        for path, item in (self.document.get("paths") or {}).items():
            for method, raw in self.resolve(item).items():
                if method.upper() in self.METHODS:
                    both = [*(item.get("parameters") or []), *(raw.get("parameters") or [])]
                    parameters = {(found["in"], found["name"]): found for found in map(self.resolve, both) if found}
                    yield ApiOperation(method.upper(), path), raw | {"parameters": list(parameters.values())}

    def resolve(self, entry: Any) -> Any:
        """Follow a local `$ref`, such as `#/components/schemas/Pet`.

        Returns:
            What it points at, an empty dict when that is missing, or the entry itself when it is no reference.
        """
        while isinstance(entry, dict) and isinstance(reference := entry.get("$ref"), str):
            entry = self.document
            for part in reference.removeprefix("#/").split("/"):
                name = part.replace("~1", "/").replace("~0", "~")
                entry = entry[int(name)] if isinstance(entry, list) else entry.get(name, {})
        return entry

    def path_of(self, request: HttpRequest) -> str:
        """Read the path of a request without its query and the prefixes of the servers.

        Returns:
            The path as the templates write it.
        """
        path = urlsplit(request.target).path or "/"
        for prefix in self._prefixes:
            if path == prefix or path.startswith(prefix + "/"):
                return path.removeprefix(prefix) or "/"
        return path

    def match(self, request: HttpRequest) -> ApiOperation | None:
        """Find the operation of a request. The template with the fewest placeholders wins.

        Returns:
            The operation, or None when the request is not documented.
        """
        path = self.path_of(request)
        method = request.method.upper()
        return next((op for op in self._routes if op.method == method and op.pattern.fullmatch(path)), None)

    def route(self, request: HttpRequest) -> str:
        """Name the operation of a request.

        Returns:
            Its name, or the method and the raw path when the request is not documented.
        """
        operation = self.match(request)
        return operation.name if operation else f"{request.method} {urlsplit(request.target).path}"
