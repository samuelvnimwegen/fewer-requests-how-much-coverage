"""Match a suite recording to documented routes and keep the guess for other calls."""

import hashlib
import re
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self
from urllib.parse import unquote, urlsplit

import yaml

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.privacy import private_file
from lesstests.record.proxy import Address
from lesstests.suite.layout import Call, SuiteSource
from lesstests.suite.routes import RouteShapes

MAX_DESCRIPTION = 8 * 1024 * 1024
_PARAMETER = re.compile(r"\{[^/{}]+\}")
type Origin = tuple[str, str, int | None]


def _origin(url: str) -> Origin | None:
    if url.startswith("/") and not url.startswith("//"):
        return None
    parts = urlsplit(url)
    if not parts.hostname:
        return None
    port = parts.port
    if (parts.scheme, port) in {("http", 80), ("https", 443)}:
        port = None
    return parts.scheme, parts.hostname, port


def _matches(literals: tuple[str, ...], value: str) -> bool:
    # Each gap must hold at least one character. Find separators from the left without regex backtracking.
    if len(literals) == 1:
        return value == literals[0]
    if not value.startswith(literals[0]) or not value.endswith(literals[-1]):
        return False
    end = len(literals[0])
    for literal in literals[1:-1]:
        position = value.find(literal, end + 1)
        if position < 0:
            return False
        end = position + len(literal)
    return end < len(value) - len(literals[-1])


@dataclass(frozen=True, slots=True)
class _Route:
    method: str
    source: str
    path: str
    server: Origin | None
    segments: tuple[tuple[str, ...], ...]

    @property
    def rank(self) -> tuple[bool, int, int]:
        count = self.path.count("{")
        return bool(count), -sum(len(text) for part in self.segments for text in part), count

    def accepts(self, origin: Origin | None, multiple: bool) -> bool:
        if not origin:
            return True
        if not self.server:
            return not multiple
        scheme, host, port = self.server
        return (not scheme or scheme == origin[0]) and (host, port) == origin[1:]


class _RouteIndex:
    """Narrow a ranked list of equal length paths by one literal segment."""

    def __init__(self, routes: list[_Route]) -> None:
        self.routes = routes
        self.position = 0
        self.groups: dict[str, list[_Route]] = defaultdict(list)
        # A template at this position could match several groups. Only split on fixed text.
        best = 1
        for position in range(len(routes[0].segments)):
            parts = [route.segments[position] for route in routes]
            if all(len(part) == 1 for part in parts):
                count = len(set(parts))
                if count > best:
                    best = count
                    self.position = position
        if best > 1:
            for route in routes:
                self.groups[route.segments[self.position][0]].append(route)

    def candidates(self, pieces: tuple[str, ...]) -> list[_Route]:
        """Find routes that can still match this path.

        Returns:
            The candidates in their original rank order.
        """
        return self.groups.get(pieces[self.position], []) if self.groups else self.routes


class OpenApiRoutes:
    """Resolve each recorded call once. Keep distinct services separate even when their paths are identical."""

    def __init__(
        self, routes: list[_Route], calls: list[Call] | SuiteSource, document: dict[str, Any] | None = None
    ) -> None:
        """Prefer literal paths over templates, even if the literal path does not know this method.

        Raises:
            ValueError: If the recording names services that one description cannot identify.
        """
        self.document = document or {}
        by_depth: dict[int, list[_Route]] = defaultdict(list)
        for route in sorted(routes, key=lambda route: route.rank):
            by_depth[len(route.segments)].append(route)
        indexes = {depth: _RouteIndex(group) for depth, group in by_depth.items()}
        documented = {f"{route.method} {route.path}" for route in routes}
        if any(c.service for c in calls):
            raise ValueError("A single --openapi file cannot describe named services. Omit --openapi.")
        origins = [None if c.target.startswith("/") else _origin(c.target) for c in calls]
        services = {origin: number for number, origin in enumerate(dict.fromkeys(origins), 1)}
        guesses = RouteShapes.learn(calls)
        self._names: dict[tuple[str, str], str] = {}
        self.openapi_calls: list[int] = []
        self.matched: dict[int, str] = {}
        self.learned_calls: list[int] = []
        self.unchecked_host = 0
        self.services = len(services)
        for index, (call, origin) in enumerate(zip(calls, origins, strict=True), 1):
            pieces = tuple(unquote(part, errors="surrogateescape") for part in (call.raw_path or "/").split("/"))
            routes_at_depth = indexes.get(len(pieces))
            candidates = routes_at_depth.candidates(pieces) if routes_at_depth else []
            choice = self._match(candidates, pieces, call.method.upper(), origin)
            if choice:
                name = f"{choice.method} {choice.path}"
                self.openapi_calls.append(index)
                if self.document:
                    self.matched[index] = choice.source
                self.unchecked_host += int(not origin or not choice.server)
            else:
                name = guesses.operation(call)
                if name in documented:
                    name = f"guess {name}"
                self.learned_calls.append(index)
            if self.services > 1:
                name = f"service{services[origin]} {name}"
            self._names[call.method, call.target] = name

    def _match(
        self, routes: list[_Route], pieces: tuple[str, ...], method: str, origin: Origin | None
    ) -> _Route | None:
        best = None
        choice = None
        for route in routes:
            if best and route.rank != best.rank:
                break
            if not route.accepts(origin, self.services > 1):
                continue
            if not all(_matches(literals, value) for literals, value in zip(route.segments, pieces, strict=True)):
                continue
            # Some descriptions give the same parameter different names for different methods.
            if best and route.path != best.path and _PARAMETER.sub("{}", route.path) != _PARAMETER.sub("{}", best.path):
                return None
            best = route
            if route.method == method:
                # A single deployed URL can come from two different paths in the document.
                if choice and (choice.path != route.path or (self.document and choice.source != route.source)):
                    return None
                choice = route
        return choice

    @classmethod
    def source(cls, value: str | Path, recording: Path, upstream: Address | None = None) -> Path:
        """Resolve a file or save a private snapshot beside the recording before using it.

        Returns:
            The original file or a stable snapshot for this recording and URL.

        Raises:
            ValueError: If the URL is not local or the response cannot be used.
        """
        if isinstance(value, Path):
            return value
        from_path = value.startswith("/")
        try:
            if not value or value.startswith("//"):
                raise ValueError
            if "://" not in value:
                if not upstream or not from_path or Path(value).exists():
                    return Path(value)
                local = upstream.loopback()
                host = f"[{local.host}]" if ":" in local.host else local.host
                value = f"http://{host}:{local.port}{value}"
            url = urlsplit(value)
            if url.scheme not in ("http", "https") or url.username is not None or url.fragment or url.port == 0:
                raise ValueError
            address = Address(url.hostname or "", url.port or (443 if url.scheme == "https" else 80)).loopback()
        except ValueError as error:
            raise ValueError(
                "--openapi needs a file or a loopback HTTP(S) URL without credentials or fragments."
            ) from error
        digest = hashlib.sha256(value.encode()).hexdigest()[:16]
        suffix = ".json" if url.path.endswith(".json") else ".yaml"
        path = recording.with_name(f"{recording.stem}.openapi-{digest}{suffix}")
        if path.is_symlink():
            raise ValueError(f"Refusing a symlink for the --openapi snapshot at {path}.")
        if path.is_file():
            print(f"Using saved OpenAPI description in {path}")
            return path
        print("Fetching --openapi from the loopback server.", flush=True)
        connection = HTTPSConnection if url.scheme == "https" else HTTPConnection
        try:
            with closing(connection(address.host, address.port, timeout=10)) as client:
                client.request("GET", (url.path or "/") + ("?" + url.query if url.query else ""))
                with client.getresponse() as response:
                    if from_path and response.status == 404:
                        raise ValueError("No such --openapi file. The upstream path also returned HTTP 404.")
                    if response.status != 200:
                        raise ValueError(f"--openapi returned HTTP {response.status}. Redirects are disabled.")
                    data = response.read(MAX_DESCRIPTION + 1)
                    if len(data) > MAX_DESCRIPTION:
                        raise ValueError("--openapi exceeds the 8 MiB limit.")
                    if response.length:
                        raise ValueError("Incomplete --openapi response.")
        except (HTTPException, OSError, UnicodeError) as error:
            raise ValueError("Could not fetch --openapi from the loopback server.") from error
        with TemporaryDirectory(dir=path.parent) as folder:
            candidate = Path(folder) / path.name
            candidate.write_bytes(data)
            cls.load(candidate, [])
        file = private_file(path, exclusive=True)
        try:
            with file:
                file.buffer.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        print(f"Saved OpenAPI description in {path}")
        return path

    @classmethod
    def load(
        cls, path: Path, calls: list[Call] | SuiteSource, base_path: str | None = None, *, with_sources: bool = False
    ) -> Self:
        """Read a local OpenAPI 3 or Swagger 2 file, optionally replacing its server path.

        With sources, retain the document and map calls to original operations only when unambiguous.

        Returns:
            The routes of this recording.

        Raises:
            ValueError: If the file or path cannot be used.
        """
        if base_path is not None and (not base_path.startswith("/") or re.search(r"[?#{}]", base_path)):
            raise ValueError("--base-path must be a fixed path starting with /")
        try:
            document = ApiDescription.document(path)
            if not isinstance(document, dict) or not (
                str(document.get("openapi")).startswith("3.") or str(document.get("swagger")) == "2.0"
            ):
                raise ValueError
            api = ApiDescription.from_document(document)
            routes = []
            for operation in api.operations:
                if not operation.path.startswith("/"):
                    raise ValueError
                for url in cls._servers(document, operation.path, operation.method):
                    prefix = base_path if base_path is not None else urlsplit(url).path
                    full = prefix.rstrip("/") + operation.path
                    if not full.startswith("/"):
                        full = "/" + full
                    segments = tuple(
                        tuple(unquote(part, errors="surrogateescape") for part in _PARAMETER.split(segment))
                        for segment in full.split("/")
                    )
                    routes.append(_Route(operation.method, operation.name, full, _origin(url), segments))
        except (ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError, RecursionError) as error:
            raise ValueError("Check --openapi. Expected OpenAPI 3 or Swagger 2 with operations in paths.") from error
        if not routes:
            raise ValueError("Check --openapi. No operations in paths. Inline referenced path definitions first.")
        return cls(routes, calls, document if with_sources else None)

    @staticmethod
    def _servers(document: dict[str, Any], path: str, method: str) -> list[str]:
        if "swagger" in document:
            host, prefix = document.get("host"), document.get("basePath") or "/"
            if not host:
                return [prefix]
            return [f"{scheme + ':' if scheme else ''}//{host}{prefix}" for scheme in document.get("schemes") or [""]]
        item = document["paths"][path]
        operation = item.get(method.lower(), {})
        servers = operation.get("servers") or item.get("servers") or document.get("servers") or []
        urls = []
        for server in servers:
            url = server["url"]
            for key, value in server.get("variables", {}).items():
                url = url.replace("{" + key + "}", str(value["default"]))
            if "{" in url or "}" in url:
                raise ValueError
            urls.append(url)
        return urls or ["/"]

    def operation(self, call: Call) -> str:
        """Name a call from the recording.

        Returns:
            Its documented or learned operation.
        """
        return self._names[call.method, call.target]

    def summary(self) -> dict[str, Any]:
        """Identify calls by position without copying URLs or test data.

        Returns:
            Counts and call numbers in recording order.
        """
        return {
            "openapi": len(self.openapi_calls),
            "learned": len(self.learned_calls),
            "openapi_calls": self.openapi_calls,
            "learned_calls": self.learned_calls,
            "unchecked_host": self.unchecked_host,
            "services": self.services,
        }

    @staticmethod
    def report(summary: dict[str, Any]) -> list[str]:
        """Show the source of each call in the printed report.

        Returns:
            Lines to append to the budget table.
        """
        lines = ["", "Routes by call number, starting at 1 after the recording head."]
        for source, label in (("openapi", "OpenAPI"), ("learned", "the guess")):
            numbers = summary[source + "_calls"]
            spans = []
            for _, group in groupby(enumerate(numbers), key=lambda pair: pair[1] - pair[0]):
                values = [number for _, number in group]
                spans.append(str(values[0]) if len(values) == 1 else f"{values[0]} to {values[-1]}")
            noun = "call" if len(numbers) == 1 else "calls"
            lines.append(f"* {len(numbers)} {noun} from {label} ({', '.join(spans) or 'none'}).")
        if summary["services"] > 1:
            lines.append("Calls with different origins were kept separate. A missing origin counts as its own group.")
        if count := summary["unchecked_host"]:
            lines.append(f"Matched calls without a host check: {count}. Check that they belong to this API.")
        return lines
