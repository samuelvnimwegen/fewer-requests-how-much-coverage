"""Reads and replaces single values of a request, and translates between a test's values and the ones sent."""

import json
import re
from dataclasses import dataclass, replace
from typing import Any, Self
from urllib.parse import quote, unquote, unquote_plus, urlsplit
from xml.sax.saxutils import escape, unescape

from lesstests.faults.faults import JsonDocument
from lesstests.http.api import ApiDescription, Operation
from lesstests.http.exchange import Body, Exchange, HttpRequest, HttpResponse
from lesstests.wire.plan import Change, Place


class WireText:
    """Writes a value the way it travels as text, in a query, a path or XML."""

    @staticmethod
    def of(value: Any) -> str:
        """Write one value as text.

        Returns:
            The text itself for a string, otherwise the JSON form, like `true` or `12`.
        """
        return value if isinstance(value, str) else json.dumps(value)

    @classmethod
    def like(cls, shape: Any, value: Any) -> Any:
        """Give a value the JSON type of the value it replaces, where its text allows that.

        Returns:
            A text when `shape` is one or the value reads as nothing else, otherwise the number or boolean.
        """
        text = cls.of(value)
        if isinstance(shape, str):
            return text
        try:
            parsed = json.loads(text)
        except ValueError:
            return text
        return text if isinstance(parsed, (dict, list)) else parsed


class RequestValues:
    """The values of one request by their place: query values, path values and the leaves of a JSON body.

    Query and path values are read as text. Body values keep their JSON type. A body counts as JSON only when its
    content type says so and it parses.
    """

    _SLOT = re.compile(r"\{[^{}/]+\}")

    def __init__(self, request: HttpRequest, operation: Operation | None, label: str = "") -> None:
        """Keep the request and the operation it belongs to, which names its path values."""
        self.request = request
        self.operation = operation
        self.label = operation.name if operation is not None else label
        self._target = urlsplit(request.target)

    @classmethod
    def of(cls, request: HttpRequest, api: ApiDescription) -> Self:
        """Match the request to its operation. A request without one is labelled by its method and path.

        Returns:
            The values of the request.
        """
        operation = api.match(request.method, request.target)
        return cls(request, operation, f"{request.method} {api.path_of(request.target)}")

    def places(self) -> dict[Place, Any]:
        """List every value of the request.

        Returns:
            The values by place, in the order query, path, body.
        """
        found: dict[Place, Any] = {}
        repeats: dict[str, int] = {}
        for part in self._query():
            name, _, value = part.partition("=")
            name = unquote_plus(name)
            found[Place(Place.QUERY, (name, repeats.get(name, 0)))] = unquote_plus(value)
            repeats[name] = repeats.get(name, 0) + 1
        segments = self._target.path.split("/")
        for name, index in self._slots().items():
            found[Place(Place.PATH, (name,))] = unquote(segments[index])
        document = self._document()
        for location in document.locations if document else []:
            if not isinstance(location.value, (dict, list)):
                found[Place(Place.BODY, location.path)] = location.value
        return found

    def replace(self, place: Place, value: Any) -> HttpRequest | None:
        """Put a new value in one place and leave every other byte of the request alone.

        Returns:
            The changed request, or None when the request has no such place.
        """
        if place not in self.places():
            return None
        if place.location == Place.BODY:
            return self._with_leaf(place, value)
        text = quote(WireText.of(value), safe="")
        path, parts = self._target.path, self._query()
        if place.location == Place.PATH:
            segments = path.split("/")
            segments[self._slots()[str(place.path[0])]] = text
            path = "/".join(segments)
        else:
            name, repeat = place.path
            matching = [index for index, part in enumerate(parts) if unquote_plus(part.partition("=")[0]) == name]
            index = matching[int(repeat)]
            parts[index] = f"{parts[index].partition('=')[0]}={text}"
        return replace(self.request, target=path + ("?" + "&".join(parts) if parts else ""))

    def apply(self, change: Change) -> HttpRequest | None:
        """Make one change: a new value, or the value removed.

        Returns:
            The changed request, or None when the request has no such place.
        """
        return self.without(change.place) if change.remove else self.replace(change.place, change.value)

    def without(self, place: Place) -> HttpRequest | None:
        """Take a query value or a named body member out of the request. A path value cannot leave.

        Returns:
            The changed request, or None when the place is missing or cannot be removed.
        """
        if place not in self.places() or place.location == Place.PATH:
            return None
        if place.location == Place.QUERY:
            name, repeat = place.path
            parts = self._query()
            matching = [index for index, part in enumerate(parts) if unquote_plus(part.partition("=")[0]) == name]
            del parts[matching[int(repeat)]]
            return replace(self.request, target=self._target.path + ("?" + "&".join(parts) if parts else ""))
        document = self._document()
        location = next(item for item in document.locations if item.path == place.path) if document else None
        if document is None or location is None or not place.path or not isinstance(place.path[-1], str):
            return None
        text = document.text[: location.member_start] + document.text[location.member_end :]
        return replace(self.request, body=Body(text.encode(document.encoding, errors="surrogatepass")))

    def _query(self) -> list[str]:
        return self._target.query.split("&") if self._target.query else []

    def _slots(self) -> dict[str, int]:
        """Find the path segments that fill a `{name}` of the route. The server prefix sits in front, so count back.

        Returns:
            The segment index per name.
        """
        if self.operation is None:
            return {}
        template = self.operation.path.strip("/").split("/")
        offset = len(self._target.path.split("/")) - len(template)
        if offset < 0:
            return {}
        return {part[1:-1]: offset + index for index, part in enumerate(template) if self._SLOT.fullmatch(part)}

    def _document(self) -> JsonDocument | None:
        if "json" not in (self.request.headers.get("Content-Type") or "").lower():
            return None
        return JsonDocument.parse(self.request.body.data)

    def _with_leaf(self, place: Place, value: Any) -> HttpRequest | None:
        document = self._document()
        if document is None:
            return None
        location = next(
            item for item in document.locations if item.path == place.path and not isinstance(item.value, (dict, list))
        )
        text = document.text[: location.start] + json.dumps(value) + document.text[location.end :]
        return replace(self.request, body=Body(text.encode(document.encoding, errors="surrogatepass")))


@dataclass(frozen=True, slots=True)
class Swap:
    """A value the test sent, the value the proxy sent in its place, and the field name it went by."""

    name: str
    own: Any
    sent: Any


class Swaps:
    """The swaps made so far in one test run. They translate answers back and later requests forward.

    A value is translated only when it equals a swapped value exactly, as text. When several swaps fit, the one
    with the same field name wins, then the first one made.
    """

    STALE_HEADERS = ("content-length", "etag", "content-md5", "digest", "repr-digest", "content-digest")
    _ELEMENT = re.compile(r"<([\w:.-]+)([^<>]*)>([^<]*)</\1>")

    def __init__(self) -> None:
        """Start without swaps."""
        self._swaps: list[Swap] = []

    def add(self, swap: Swap) -> None:
        """Remember one swap. A swap that changed nothing is left out."""
        if WireText.of(swap.own) != WireText.of(swap.sent):
            self._swaps.append(swap)

    def _find(self, value: Any, name: str, *, sent: bool) -> Swap | None:
        if value is None:
            return None
        text = WireText.of(value)
        fitting = [swap for swap in self._swaps if WireText.of(swap.sent if sent else swap.own) == text]
        return next((swap for swap in fitting if swap.name == name), fitting[0] if fitting else None)

    def answer(self, exchange: Exchange) -> tuple[HttpResponse, int]:
        """Give the test its own values again in a JSON or XML answer.

        Returns:
            The answer for the test, and how many values were put back.
        """
        response = exchange.response
        if not self._swaps:
            return response, 0
        document = JsonDocument.read(exchange)
        if document is not None:
            return self._json_answer(response, document)
        if "xml" in (response.headers.get("Content-Type") or "").lower():
            return self._xml_answer(response)
        return response, 0

    def _json_answer(self, response: HttpResponse, document: JsonDocument) -> tuple[HttpResponse, int]:
        parts: list[str] = []
        cursor = 0
        for location in document.locations:
            name = next((key for key in reversed(location.path) if isinstance(key, str)), "")
            leaf = not isinstance(location.value, (dict, list))
            swap = self._find(location.value, name, sent=True) if leaf else None
            if swap is not None:
                token = json.dumps(WireText.like(location.value, swap.own))
                parts += [document.text[cursor : location.start], token]
                cursor = location.end
        if not parts:
            return response, 0
        parts.append(document.text[cursor:])
        body = Body("".join(parts).encode(document.encoding, errors="surrogatepass"))

        # The document was unpacked to edit it, so it goes on without its content encoding.
        headers = response.headers.without("content-encoding", *self.STALE_HEADERS)
        return replace(response, body=body, headers=headers), len(parts) // 2

    def _xml_answer(self, response: HttpResponse) -> tuple[HttpResponse, int]:
        try:
            text = response.body.data.decode("utf-8")
        except UnicodeDecodeError:
            return response, 0
        count = 0

        def put_back(element: re.Match[str]) -> str:
            nonlocal count
            swap = self._find(unescape(element[3]), element[1], sent=True)
            if swap is None:
                return element[0]
            count += 1
            return f"<{element[1]}{element[2]}>{escape(WireText.of(swap.own))}</{element[1]}>"

        changed = self._ELEMENT.sub(put_back, text)
        if not count:
            return response, 0
        return replace(
            response, body=Body(changed.encode("utf-8")), headers=response.headers.without(*self.STALE_HEADERS)
        ), count

    def forward(self, values: RequestValues, skip: set[Place]) -> tuple[HttpRequest, list[dict[str, Any]]]:
        """Send a later request on with the new value wherever it carries a swapped value of the test.

        Returns:
            The request to send, and one row per value that was translated.
        """
        request = values.request
        rows: list[dict[str, Any]] = []
        for place, value in values.places().items() if self._swaps else []:
            swap = None if place in skip else self._find(value, place.name, sent=False)
            if swap is None:
                continue
            new = WireText.like(value, swap.sent)
            changed = RequestValues(request, values.operation).replace(place, new)
            if changed is not None:
                request = changed
                rows.append({"place": place.to_dict(), "own": value, "value": new})
        return request, rows
