"""The connection to the API and how its answers are read."""

import http.client
import socket
from collections.abc import Callable
from email.errors import (
    FirstHeaderLineIsContinuationDefect,
    MisplacedEnvelopeHeaderDefect,
    MissingHeaderBodySeparatorDefect,
)
from email.message import Message
from typing import Self

from lesstests.api_traffic.request_response import Body, Headers, HttpResponse

CONNECT_SECONDS = 60.0


HOP_BY_HOP = (
    "connection",
    "http2-settings",
    "keep-alive",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
)


class _Answer(http.client.HTTPResponse):
    """Reads the final answer and forwards the informational replies before it on the same buffered stream."""

    def __init__(
        self,
        trailers: bytearray,
        forward: Callable[[HttpResponse, None], None] | None,
        connection: socket.socket,
        *,
        asked: bool,
        method: str | None = None,
    ) -> None:
        """Forward nothing without `forward`, and a 100 only if the client asked for it."""
        super().__init__(connection, method=method)
        self._trailers = trailers
        self._forward = forward
        self._asked = asked

    def begin(self) -> None:
        """Read up to the headers of the final answer.

        Raises:
            HTTPException: If the service keeps sending informational replies or sends a broken header line.
        """
        initial = self.headers
        for count in range(101):
            super().begin()
            if _broken(self.headers):
                raise http.client.HTTPException("The API sent a broken header line")

            # The standard reader already consumes 100 Continue. A 101 ends HTTP processing.
            if self.status == 101 or not 100 <= self.status < 200:
                return
            if count == 100:
                raise http.client.HTTPException("Too many informational replies")
            if self._forward is not None:
                self._forward(HttpResponse(self.status, self.reason, Headers(tuple(self.getheaders())), Body()), None)
            self.headers = initial

    def _read_status(self) -> tuple[str, int, str]:
        version, status, reason = super()._read_status()  # pyright: ignore[reportAttributeAccessIssue]
        if status == 100 and self._asked and self._forward is not None:
            self._forward(HttpResponse(status, reason.strip(), Headers(), Body()), None)
        return version, status, reason

    def _read_and_discard_trailer(self) -> None:
        # Keep the trailer fields that http.client normally discards after the last chunk.
        for name, value in http.client.parse_headers(self.fp).items():
            self._trailers.extend(f"{name}: {value}\r\n".encode("latin-1"))


class _HttpConnection(http.client.HTTPConnection):
    """Keep the target bytes, and use the time limit for connecting only if the answer has none."""

    def limit(self, seconds: float | None) -> Self:
        """Choose how long each read of the answer may take. None waits as long as the client does.

        Returns:
            This connection.
        """
        self._limit = seconds
        self.timeout = CONNECT_SECONDS if seconds is None else seconds
        return self

    def connect(self) -> None:
        """Open the connection and set the limit for the answer."""
        super().connect()
        self.sock.settimeout(self._limit)

    def _encode_request(self, request: str) -> bytes:
        # Undo the handler's one to one decoding when writing the request line upstream.
        return request.encode("latin-1")


class _HttpsConnection(_HttpConnection, http.client.HTTPSConnection):
    pass


def _broken(headers: Message) -> bool:
    """Check for a line that ends the parsing early, which would drop all headers after it.

    Returns:
        True if a header line has no name and colon in the right place.
    """
    lost = (MissingHeaderBodySeparatorDefect, FirstHeaderLineIsContinuationDefect, MisplacedEnvelopeHeaderDefect)
    return any(isinstance(defect, lost) for defect in headers.defects)
