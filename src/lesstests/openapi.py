"""Reads an OpenAPI 3 or Swagger 2 description and names the operation of a request, as RESTCov does."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlsplit

import yaml

from lesstests.http_exchange import HttpRequest


@dataclass(frozen=True, slots=True)
class ApiOperation:
    """One documented operation, such as `GET /pets/{id}`, with its raw description."""

    method: str
    path: str

    @property
    def name(self) -> str:
        """The method and the path template."""
        return f"{self.method} {self.path}"

    def matches(self, method: str, path: str) -> bool:
        """Check a request against the template.

        Returns:
            True when the method is the same and the path fits.
        """
        return method.upper() == self.method and self._pattern(self.path).fullmatch(path) is not None

    @staticmethod
    @cache
    def _pattern(template: str) -> re.Pattern[str]:
        return re.compile(re.sub(r"\{[^/]+\}", "[^/]+", template))


class ApiDescription:
    """The documented operations of an API and the path prefixes of its servers."""

    METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"})

    def __init__(self, document: dict[str, Any], base_path: str = "") -> None:
        """Read the operations. `base_path` is one more prefix to strip."""
        self.document = document
        servers = [urlsplit(server.get("url", "")).path for server in document.get("servers") or []]
        prefixes = [document.get("basePath") or "", *servers, base_path]
        self._prefixes = [prefix.rstrip("/") for prefix in prefixes if prefix.rstrip("/")]
        self.operations = {operation: raw for operation, raw in self._read()}

    @classmethod
    def load(cls, path: Path, base_path: str = "") -> Self:
        """Read a JSON or YAML file.

        Returns:
            The description.
        """
        text = path.read_text(encoding="utf-8")
        return cls(json.loads(text) if path.suffix == ".json" else yaml.safe_load(text), base_path)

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
            path = path.removeprefix(prefix) or "/"
        return path

    def match(self, request: HttpRequest) -> ApiOperation | None:
        """Find the operation of a request. The template with the fewest placeholders wins.

        Returns:
            The operation, or None when the request is not documented.
        """
        path = self.path_of(request)
        found = [operation for operation in self.operations if operation.matches(request.method, path)]
        return min(found, key=lambda operation: operation.path.count("{"), default=None)

    def route(self, request: HttpRequest) -> str:
        """Name the operation of a request.

        Returns:
            Its name, or the method and the raw path when the request is not documented.
        """
        operation = self.match(request)
        return operation.name if operation else f"{request.method} {urlsplit(request.target).path}"
