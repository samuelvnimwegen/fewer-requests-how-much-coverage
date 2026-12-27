"""The server under every proxy, which ends open streams."""

import contextlib
import http.client
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lesstests.api_traffic.request_response import Exchange, HttpResponse
from lesstests.faults.fault_injector import ProxyFault
from lesstests.record.address import Address
from lesstests.record.log import ExchangeLog
from lesstests.record.websocket import WebSocketPipe
from lesstests.wire.session import WireSession

# Linger for zero seconds, which turns a close into a reset.
_RESET = struct.pack("ii", 1, 0)


class _Stream:
    """Let the server interrupt a blocked response read when a client leaves or recording stops."""

    def __init__(self, client: socket.socket, answer: http.client.HTTPResponse) -> None:
        self.deadline: float | None = None
        self.cut = False
        # The response may already own the only open reference to the upstream socket.
        self.upstream = socket.fromfd(answer.fp.fileno(), client.family, socket.SOCK_STREAM)
        self.client = socket.fromfd(client.fileno(), client.family, socket.SOCK_STREAM)

        # A client may stop sending right after its request and still read. Only a failed write shows that it left.
        self.failed = False
        self._half_closed = self._silent()

    def _silent(self) -> bool:
        """Look for the end of what the client sends.

        Returns:
            True if nothing more can arrive from the client.
        """
        try:
            return not self.client.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except BlockingIOError:
            return False
        except OSError:
            return True

    def check(self) -> None:
        """Allow one second to finish a finite reply after the client disconnects."""
        if self.deadline is None:
            if self.failed or (not self._half_closed and self._silent()):
                self.deadline = time.monotonic() + 1
        elif time.monotonic() >= self.deadline:
            self.stop()

    def stop(self) -> None:
        """Wake a blocked read or write without closing a descriptor in another thread."""
        self.cut = True
        for connection in (self.upstream, self.client):
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        """Release both extra socket references."""
        self.upstream.close()
        self.client.close()


class _LoggingServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    # The standard queue of 5 makes a burst of test clients wait for seconds or fail. The system may lower this.
    request_queue_size = 1024

    def __init__(self, listen: Address, handler: type[BaseHTTPRequestHandler], log: "ExchangeLog") -> None:
        if ":" in listen.host:
            self.address_family = socket.AF_INET6
        super().__init__((listen.host, listen.port), handler)
        self.log = log
        self.streams: set[_Stream | WebSocketPipe] = set()
        self.changed = threading.Condition()
        self.stopping = False
        self.fault: ProxyFault | None = None
        self.wire: WireSession | None = None

    def service_actions(self) -> None:
        """Check for client disconnects even when an event stream is silent."""
        with self.changed:
            for stream in self.streams:
                stream.check()

    def shutdown_request(self, request: socket.socket | tuple[bytes, socket.socket]) -> None:
        """Skip the normal goodbye for a connection that a handler marked to end with a reset."""
        # A tunnel already closed its socket.
        with contextlib.suppress(OSError):
            if (
                isinstance(request, socket.socket)
                and request.getsockopt(socket.SOL_SOCKET, socket.SO_LINGER, 8) == _RESET
            ):
                self.close_request(request)
                return
        super().shutdown_request(request)

    def stop_streams(self) -> None:
        """Give active handlers time to log the received bytes before the recording closes."""
        with self.changed:
            self.stopping = True
            for stream in self.streams:
                stream.stop()
            self.changed.wait_for(lambda: not self.streams, timeout=2)

    @property
    def buffer_response(self) -> bool:
        """Whether the proxy needs the whole answer before it can reply to the test."""
        return self.fault is not None or self.wire is not None

    def response(self, exchange: Exchange) -> HttpResponse:
        """Apply the configured fault.

        Returns:
            The response the client receives, including any requested edit.
        """
        fault = self.fault
        return fault.apply(exchange) if fault is not None else exchange.response
