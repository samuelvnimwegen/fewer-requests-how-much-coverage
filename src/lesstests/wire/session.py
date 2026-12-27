"""Applies one plan to the traffic of one test run and logs every request it changed or added."""

import http.client
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Exchange, HttpRequest, HttpResponse
from lesstests.wire.plan import Place, WirePlan
from lesstests.wire.rewrite import RequestValues, Swap, Swaps

_MISSING = object()


@dataclass(slots=True)
class Passage:
    """One request on its way through the proxy: as the test sent it and as it goes on to the service."""

    position: int
    values: RequestValues
    sent: HttpRequest
    entry: dict[str, Any] | None = None

    @property
    def original(self) -> HttpRequest:
        """The request as the test sent it."""
        return self.values.request


class WireSession:
    """Apply one plan to a test that sends one request at a time and log its changes."""

    def __init__(self, plan: WirePlan, api: ApiDescription) -> None:
        """Start a run of the plan. The API description names the operation of each request."""
        self.plan = plan
        self._api = api
        self._lock = threading.Lock()
        self._seen = 0
        self._swaps = Swaps()
        self._changed: list[dict[str, Any]] = []
        self._answered: set[int] = set()
        self._extras: list[dict[str, Any]] = []
        self._missed: list[dict[str, Any]] = []

    def outgoing(self, request: HttpRequest) -> Passage:
        """Take the next request of the test and apply the edits planned for its place.

        Returns:
            The passage, with the request to send on.
        """
        with self._lock:
            position, self._seen = self._seen, self._seen + 1
            values = RequestValues.of(request, self._api)
            sent = request
            edits: list[dict[str, Any]] = []
            swaps: list[Swap] = []
            edited: set[Place] = set()
            for edit in (edit for edit in self.plan.edits if edit.position == position):
                place = edit.change.place
                current = RequestValues(sent, values.operation, values.label)
                own = current.places().get(place, _MISSING)
                changed = current.replace(place, edit.change.value) if edit.operation == values.label else None
                if changed is None or own is _MISSING:
                    reason = "the request has no such value" if edit.operation == values.label else values.label
                    self._missed.append({**edit.to_dict(), "found": reason})
                    continue
                sent = changed
                edited.add(place)
                edits.append({"place": place.to_dict(), "own": own, "value": edit.change.value})
                swaps.append(Swap(place.name, own, edit.change.value))
            carried: list[dict[str, Any]] = []
            if self.plan.translate_back:
                # Only swaps of earlier requests count here. The edits of this request have just been applied.
                sent, carried = self._swaps.forward(RequestValues(sent, values.operation, values.label), edited)
            if self._changes_route(values, sent):
                # Two safe edits together can hit a fixed route. Discard their swaps too.
                for row in edits + carried:
                    self._missed.append(
                        {"position": position, "operation": values.label, **row, "found": "would change the route"}
                    )
                return Passage(position, values, request)
            if self.plan.translate_back:
                for swap in swaps:
                    self._swaps.add(swap)
            passage = Passage(position, values, sent)
            if edits or carried:
                passage.entry = self._entry(passage, edits, carried)
            return passage

    def _changes_route(self, values: RequestValues, sent: HttpRequest) -> bool:
        path = sent.target.partition("?")[0]
        if path == values.request.target.partition("?")[0]:
            return False
        return any(part in (".", "..") for part in path.split("/")) or (
            self._api.match(sent.method, sent.target) != values.operation
        )

    def incoming(self, passage: Passage, response: HttpResponse) -> HttpResponse:
        """Take the answer of the service and give the test its own values again where the plan asks for it.

        Returns:
            The answer for the test.
        """
        with self._lock:
            translated, count = self._swaps.answer(Exchange(passage.sent, response))
            if count and passage.entry is None:
                passage.entry = self._entry(passage, [], [])
            if passage.entry is not None:
                passage.entry.update(upstream=response.to_dict(), translated_back=count)
            return translated

    def send_extras(self, passage: Passage, send: Callable[[HttpRequest], HttpResponse]) -> None:
        """Send the extra requests planned after this request, through the proxy's own way to the service."""
        with self._lock:
            self._answered.add(passage.position)
        label = passage.values.label
        for extra in (extra for extra in self.plan.extras if extra.position == passage.position):
            request: HttpRequest | None = passage.original
            for change in extra.changes if extra.operation == label else ():
                values = RequestValues(request, passage.values.operation, label) if request else None
                request = values.replace(change.place, change.value) if values else None
            if extra.operation != label or request is None:
                found = "the request has no such value" if extra.operation == label else label
                with self._lock:
                    self._missed.append({**extra.to_dict(), "found": found})
                continue
            if self._changes_route(passage.values, request):
                with self._lock:
                    self._missed.append({**extra.to_dict(), "found": "would change the route"})
                continue
            row = {"position": passage.position, "tag": extra.tag, "operation": label, "request": request.to_dict()}
            try:
                row["response"] = send(request).to_dict()
            except (OSError, http.client.HTTPException) as error:
                row["error"] = str(error)
            with self._lock:
                self._extras.append(row)

    def log(self) -> dict[str, Any]:
        """Close the run and hand over its log. An edit or extra whose request never came counts as missed.

        Returns:
            The plan, the number of requests seen and the three lists.
        """
        with self._lock:
            late = [
                {**planned.to_dict(), "found": "the test sent no request at this place"}
                for planned in (*self.plan.edits, *self.plan.extras)
                if planned.position >= self._seen
            ]
            late.extend(
                {**extra.to_dict(), "found": "no answer to the original request"}
                for extra in self.plan.extras
                if extra.position < self._seen and extra.position not in self._answered
            )
            return {
                "plan": self.plan.to_dict(),
                "requests": self._seen,
                "changed": list(self._changed),
                "extras": list(self._extras),
                "missed": [*self._missed, *late],
            }

    def _entry(self, passage: Passage, edits: list[dict[str, Any]], carried: list[dict[str, Any]]) -> dict[str, Any]:
        entry = {
            "position": passage.position,
            "operation": passage.values.label,
            "original": passage.original.to_dict(),
            "sent": passage.sent.to_dict(),
            "edits": edits,
            "carried": carried,
        }
        self._changed.append(entry)
        return entry
