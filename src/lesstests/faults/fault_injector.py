"""Apply a selected fault to the first matching response at the proxy."""

import threading
from dataclasses import replace
from uuid import uuid4

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Exchange, HttpResponse
from lesstests.faults.fault_discovery import JsonDocument, ResponseFaults
from lesstests.faults.fault_types import Edit, FaultFamily, FaultHit


class ProxyFault:
    """Apply one family once across the proxy's concurrent handlers, to the first answer its rule allows."""

    def __init__(self, api: ApiDescription, family: FaultFamily, execution: str = "", observe: bool = False) -> None:
        """Arm the proxy with a family from the inventory."""
        self.receipt = uuid4().hex if execution else ""
        self.execution = execution
        self.observe = observe
        self.sent = False
        self._api = api
        self._family = family
        self._whole = family.whole
        self._hit: FaultHit | None = None
        self._lock = threading.Lock()

    @property
    def hit(self) -> FaultHit | None:
        """Read the recorded hit.

        Returns:
            The original exchange and its changes after a match.
        """
        return self._hit

    @property
    def applied(self) -> bool:
        """Check the fault state.

        Returns:
            Whether a response received the armed fault.
        """
        return self._hit is not None

    def apply(self, exchange: Exchange) -> HttpResponse:
        """Try the armed family.

        Returns:
            The changed response on the first match or the upstream response.
        """
        response = exchange.response
        with self._lock:
            if self.applied or (
                self.execution and exchange.request.headers.get("X-Lesstests-Execution") != self.execution
            ):
                return response
            operation = self._api.match(exchange.request.method, exchange.request.target)
            if operation is None or operation.name != self._family.operation:
                return response
            faults = ResponseFaults(operation.name, exchange)
            if faults.status == self._whole:
                if not self._family.allows(exchange):
                    return response
                status = faults.changed_status(response.status)
                self._hit = FaultHit(exchange, (Edit((), str(response.status), str(status.value)),))
                return response if self.observe else replace(response, status=status.value, reason=status.phrase)
            document = JsonDocument.read(exchange, exact=self._family.rule is not None)
            matches = [c for c in faults.candidates(document) if c.family == self._whole] if document else []

            # A true value rule looks at every place the family matches, and one hit changes them all.
            if document and matches and self._family.allows(exchange, (c.location.value for c in matches)):
                changed, edits = document.rewrite(response, matches)
                self._hit = FaultHit(exchange, edits)
                return response if self.observe else changed
        return response
