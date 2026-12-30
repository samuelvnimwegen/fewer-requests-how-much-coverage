"""The eight coverage criteria of the thesis, counted from the API description and the recorded traffic.

The first seven follow RESTCov, https://github.com/2tolgahan2/RESTCov, and give the same items without running it.
The eighth, parameter values, follows Martin-Lopez, Segura and Ruiz-Cortes (A-TEST 2019).
"""

import re
from collections.abc import Iterable, Iterator
from typing import Any

from lesstests.items.documented_values import DocumentedValue, DocumentedValues, SentValues
from lesstests.items.item import Item
from lesstests.traffic.http_exchange import Exchange, HttpRequest
from lesstests.traffic.openapi import ApiDescription, ApiOperation
from lesstests.traffic.recording import RecordedTest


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
        name, sent = operation.name, SentValues(request, self._api.path_of(request), operation)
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
