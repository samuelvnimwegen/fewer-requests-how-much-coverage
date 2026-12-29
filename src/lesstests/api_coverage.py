"""The eight coverage criteria of the thesis, counted from the API description and the recorded traffic.

The first seven follow RESTCov, https://github.com/2tolgahan2/RESTCov, and give the same items without running it.
The eighth, parameter values, follows Martin-Lopez, Segura and Ruiz-Cortes (A-TEST 2019).
"""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Any, ClassVar
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.etree import ElementTree

from lesstests.http_exchange import Exchange, HttpRequest
from lesstests.openapi import ApiDescription, ApiOperation
from lesstests.recording import RecordedTest, SuiteRecording
from lesstests.selection import ExactSolver, FastPlusPlusPicker, GreedyPicker, RandomPicker, TestPicker, TestPool
from lesstests.traffic_items import Item, JsonFields


class SentValues:
    """The names and values one request sends, by the place they are in."""

    def __init__(self, request: HttpRequest, path: str, template: str) -> None:
        """Read every place. `path` is the request path without the prefix of the server."""
        kind = request.header("Content-Type").lower()
        names = re.findall(r"\{([^/}]+)\}", template)
        pattern = "([^/]+)".join(map(re.escape, re.split(r"\{[^/}]+\}", template)))
        found = re.fullmatch(pattern, path)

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
                self.texts["xml"] = list(self._xml_fields(ElementTree.fromstring(request.body)))

    @classmethod
    def _xml_fields(cls, node: ElementTree.Element, above: str = "") -> Iterator[tuple[str, str]]:
        for child in node:
            yield above + child.tag, child.text or ""
            yield from cls._xml_fields(child, f"{above}{child.tag}.")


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


class ApiCoverage:
    """The items of the eight criteria each test covers. Only documented items count.

    A `$ref` to a shared parameter counts in Swagger 2 as well, while RESTCov only follows it in OpenAPI 3.
    """

    CRITERIA = (
        "path",
        "operation",
        "parameter",
        "request_type",
        "response_type",
        "status",
        "status_class",
        "parameter_value",
    )

    def __init__(self, tests: Iterable[RecordedTest], api: ApiDescription) -> None:
        """Read what the description documents."""
        self._tests = list(tests)
        self._api = api
        values = DocumentedValues(api)
        self._values = {operation: list(values.of(raw)) for operation, raw in api.operations.items()}
        self.documented = frozenset(item for op, raw in api.operations.items() for item in self._documented(op, raw))

    def per_test(self) -> dict[str, frozenset[Item]]:
        """Collect the items of every test, as a `TestPool` takes them.

        Returns:
            The items by test name.
        """
        return {
            test.name: self.documented & {item for exchange in test.exchanges for item in self._seen(exchange)}
            for test in self._tests
        }

    def _documented(self, operation: ApiOperation, raw: dict[str, Any]) -> Iterator[Item]:
        name, document = operation.name, self._api.document
        yield "path", operation.path
        yield "operation", name
        for parameter in raw["parameters"]:
            yield "parameter", f"{name} {parameter['in']}:{parameter['name']}"
        responses = {str(status): self._api.resolve(response) for status, response in raw.get("responses", {}).items()}
        for status in responses:
            yield "status", f"{name} {status}"
            if status.isdigit():
                yield "status_class", f"{name} {status[0]}xx"
        sent = list(self._api.resolve(raw.get("requestBody") or {}).get("content") or ())
        answered = [kind for response in responses.values() for kind in response.get("content") or ()]
        if "swagger" in document:
            answered = raw.get("produces") or document.get("produces") or []
            if any(parameter["in"] in {"body", "formData"} for parameter in raw["parameters"]):
                sent = raw.get("consumes") or document.get("consumes") or []
        for criterion, kinds in (("request_type", sent), ("response_type", answered)):
            yield from ((criterion, f"{name} {self._kind(kind)}") for kind in kinds if "/*" not in kind)
        yield from (self._value_item(name, value) for value in self._values[operation])

    def _seen(self, exchange: Exchange) -> Iterator[Item]:
        """Read what one exchange shows, documented or not.

        Yields:
            The items of every criterion.
        """
        request, response = exchange.request, exchange.response
        operation = self._api.match(request)
        if operation is None:
            return
        name, sent = operation.name, SentValues(request, self._api.path_of(request), operation.path)
        yield "path", operation.path
        yield "operation", name
        for parameter in self._api.operations[operation]["parameters"]:
            if self._is_seen(parameter, request, sent):
                yield "parameter", f"{name} {parameter['in']}:{parameter['name']}"
        yield "request_type", f"{name} {self._kind(request.header('Content-Type'))}"
        yield "response_type", f"{name} {self._kind(response.header('Content-Type'))}"
        yield "status", f"{name} {response.status}"
        yield "status_class", f"{name} {response.status // 100}xx"
        yield from (self._value_item(name, value) for value in self._values[operation] if value.is_sent(sent))

    @staticmethod
    def _is_seen(parameter: dict[str, Any], request: HttpRequest, sent: SentValues) -> bool:
        """Check a parameter as RESTCov does. It never looks into a body, so the headers of the body decide.

        Returns:
            True when the request counts for the parameter.
        """
        place, name = parameter["in"], parameter["name"]
        if place in {"body", "formData"}:
            return bool(request.header("Content-Type") or request.header("Content-Length"))
        wanted = name.lower() if place == "header" else name
        return place == "path" or any(found == wanted for found, _ in sent.texts.get(place, ()))

    @staticmethod
    def _value_item(operation: str, value: DocumentedValue) -> Item:
        return "parameter_value", f"{operation} {value.location}:{value.name}={value.text}"

    @staticmethod
    def _kind(content_type: str) -> str:
        # RESTCov counts `application/problem+json` as `application/json`.
        return re.sub(r"/.*\+(json|xml)$", r"/\1", content_type.partition(";")[0].strip().lower())


class CoverageCommand:
    """Prints what the suite covers, and what smaller suites of the same size keep."""

    name = "coverage"
    help = "Count what the suite covers of the API description and compare smaller suites"
    SHARES = (0.75, 0.5, 0.25)
    SEEDS = range(30)

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        parser.add_argument("--recording", type=Path, required=True)
        parser.add_argument("--openapi", type=Path, required=True, help="API description in JSON or YAML")
        parser.add_argument(
            "--compare",
            nargs="+",
            choices=["random", "greedy", "fast++"],
            help="Compare reduce with these picks of the same size. Random and FAST++ show the mean of 30 seeds",
        )

    def run(self, args: argparse.Namespace) -> int:
        """Print the counts of the tests that passed, and the comparison when asked.

        Returns:
            The exit code, 1 when the traffic does not fit the description.
        """
        recording = SuiteRecording.load(args.recording)
        coverage = ApiCoverage(recording.passed, ApiDescription.load(args.openapi))
        items = coverage.per_test()
        pool = TestPool(items, recording.requests)
        covered: set[Item] = set().union(*items.values())
        if not covered:
            print("No request of a passed test fits an operation of the API description.", file=sys.stderr)
            return 1
        print(f"{len(pool.tests)} of {len(recording.tests)} tests passed, with {pool.cost(pool.tests)} requests.\n")
        seen, documented = (Counter(item[0] for item in group) for group in (covered, coverage.documented))
        for criterion in ApiCoverage.CRITERIA:
            print(f"{criterion:<16}{seen[criterion]:>5} of {documented[criterion]}")
        print(f"{'all':<16}{len(covered):>5} of {len(coverage.documented)}")
        if args.compare:
            self._compare(pool, args.compare, {test.name: self._text(test) for test in recording.passed})
        return 0

    def _compare(self, pool: TestPool, names: list[str], texts: dict[str, str]) -> None:
        # A half rounds up, as in the thesis.
        sizes = [max(1, int(share * len(pool.tests) + 0.5)) for share in self.SHARES]
        pickers: dict[str, list[TestPicker]] = {
            "reduce": [ExactSolver()],
            "random": [RandomPicker(seed) for seed in self.SEEDS],
            "greedy": [GreedyPicker()],
            "fast++": [FastPlusPlusPicker(texts, seed) for seed in self.SEEDS],
        }
        print("\nitems kept" + "".join(f"{f'{size} tests':>12}" for size in sizes))
        for name in ["reduce", *names]:
            kept = [fmean(len(pool.reached(picker.pick(pool, size))) for picker in pickers[name]) for size in sizes]
            print(f"{name:<10}" + "".join(f"{count:>12.1f}" for count in kept))

    @staticmethod
    def _text(test: RecordedTest) -> str:
        requests = [exchange.request for exchange in test.exchanges]
        return "\n".join(f"{one.method} {one.target} {one.body.decode(errors='replace')}" for one in requests)
