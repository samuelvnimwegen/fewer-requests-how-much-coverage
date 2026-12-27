"""The log of every exchange and what it hides."""

import threading
import time
from dataclasses import dataclass

from lesstests.api_traffic.request_response import Exchange, Headers, HttpRequest, HttpResponse
from lesstests.privacy import message as safe_message


@dataclass(frozen=True, slots=True)
class Redactor:
    """Hide the configured header values in the exchange log."""

    names: frozenset[str]

    def apply(self, exchange: Exchange) -> Exchange:
        """Replace the values of the secret headers by `<redacted>`, in the request and in the answer.

        Returns:
            The exchange as it may be stored.
        """
        request, response = exchange.request, exchange.response
        return Exchange(
            HttpRequest(request.method, request.target, self._hide(request.headers), request.body),
            HttpResponse(response.status, response.reason, self._hide(response.headers), response.body),
            exchange.sent_ns,
        )

    def _hide(self, headers: Headers) -> Headers:
        return Headers(
            tuple((key, "<redacted>" if key.lower() in self.names else value) for key, value in headers.pairs)
        )


class ExchangeLog:
    """The exchanges and errors the proxy saw since the last `take`."""

    def __init__(self) -> None:
        """Start empty."""
        self._lock = threading.Lock()
        self._exchanges: list[Exchange] = []
        self._errors: list[str] = []

    def request_time(self) -> int:
        """Read the clock used for this recording.

        Returns:
            The time the proxy received the request, in nanoseconds.
        """
        return time.time_ns()

    def sent(self, request: HttpRequest) -> None:
        """Let a recorder keep a request until the service answers."""

    def add(self, exchange: Exchange) -> None:
        """Store one exchange."""
        with self._lock:
            self._exchanges.append(exchange)

    def fail(self, message: str, sent_ns: int | None = None, *, answered: bool = False) -> None:
        """Store a request or delivery error."""
        with self._lock:
            self._errors.append(safe_message(message))

    def take(self) -> tuple[list[Exchange], list[str]]:
        """Hand over everything seen so far and start empty again.

        Returns:
            The exchanges in arrival order and the error messages.
        """
        with self._lock:
            taken = (self._exchanges, self._errors)
            self._exchanges, self._errors = [], []
            return taken
