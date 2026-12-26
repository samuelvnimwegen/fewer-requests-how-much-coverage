"""The proxies between the tests and the API, which write down every exchange."""

import contextlib
import http.client
import re
import select
import selectors
import socket
import ssl
import struct
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from email.errors import (
    FirstHeaderLineIsContinuationDefect,
    MisplacedEnvelopeHeaderDefect,
    MissingHeaderBodySeparatorDefect,
)
from email.message import Message
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BufferedReader
from ipaddress import ip_address
from pathlib import Path
from types import TracebackType
from typing import Self, cast
from urllib.parse import urlsplit

from lesstests.faults.faults import ProxyFault
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.privacy import message as safe_message
from lesstests.record.tls import CertificateAuthority
from lesstests.record.upload import Upload
from lesstests.record.upstream import HttpsUpstream, LocalLinks
from lesstests.record.websocket import WebSocketPipe
from lesstests.subject.java import JvmSettings, MavenProject
from lesstests.wire.session import WireSession

# Linger for zero seconds, which turns a close into a reset.
_RESET = struct.pack("ii", 1, 0)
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


@dataclass(frozen=True, slots=True)
class Address:
    """A host and port on this machine."""

    host: str
    port: int

    def loopback(self) -> "Address":
        """Validate a local address without looking up any host name.

        Returns:
            The numeric address to bind or connect to.

        Raises:
            ValueError: If the host is outside the loopback range.
        """
        if self.host.lower() == "localhost":
            return Address("127.0.0.1", self.port)
        with contextlib.suppress(ValueError):
            ip = ip_address(self.host)
            if (ip.version == 4 and ip.is_loopback) or str(ip) == "::1":
                return Address(str(ip), self.port)
        raise ValueError("any-local requires a loopback address (localhost, 127.x.x.x or ::1).")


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


class _ForwardingHandler(BaseHTTPRequestHandler):
    """Passes one request on to the upstream and hands the exchange to the proxy."""

    protocol_version = "HTTP/1.1"
    raw_requestline: bytes
    # Headers and body are separate writes. Waiting for the header ACK stalls persistent clients.
    disable_nagle_algorithm = True
    _stream: _Stream | WebSocketPipe | None = None

    @property
    def _proxy(self) -> _LoggingServer:
        return cast("_LoggingServer", self.server)

    def log_message(self, format: str, *args: object) -> None:
        """Keep the console quiet, the recording holds every exchange."""

    def parse_request(self) -> bool:
        """Keep the original target bytes while the standard parser checks the request.

        Returns:
            Whether the standard HTTP parser accepted the request.
        """
        # The parser splits decoded text on Unicode whitespace. These two bytes can occur
        # inside UTF-8 characters, so protect them until the parser has checked the request.
        line = self.raw_requestline
        self.raw_requestline = line.replace(b"\x85", b"%85").replace(b"\xa0", b"%A0")
        try:
            if not super().parse_request():
                return False
            if _broken(self.headers):
                self.send_error(400, "Broken header line")
                return False
        finally:
            self.raw_requestline = line
        self.requestline = line.rstrip(b"\r\n").decode("latin-1")
        self.path = line.split()[1].decode("latin-1")
        self._accepted = True

        # The standard parser misses close in a list such as "close, TE".
        options = ",".join(self.headers.get_all("Connection", [])).lower().split(",")
        self.close_connection = self.close_connection or "close" in map(str.strip, options)
        return True

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Leave a row for a request that the parser refuses, since it never gets to the forwarding code."""
        if not self._accepted or (code == 501 and (message or "").startswith("Unsupported method")):
            start = b" ".join(self.raw_requestline[:200].split()[:2]).decode("latin-1")
            reason = f"{code} {message or self.responses[code][0]}"
            self._proxy.log.fail(f"The proxy refused {start}\n{reason}", self._proxy.log.request_time())
        super().send_error(code, message, explain)

    def handle_one_request(self) -> None:
        """Release a stream after its exchange has been recorded."""
        self._stream = None
        self._accepted = False
        try:
            # The standard server hangs up on an empty line before a request (RFC 9112, 2.2).
            while cast(BufferedReader, self.rfile).peek(2)[:2] == b"\r\n":
                self.rfile.read(2)
            super().handle_one_request()
        finally:
            if self._stream is not None:
                with self._proxy.changed:
                    self._proxy.streams.remove(self._stream)
                    self._stream.close()
                    self._proxy.changed.notify_all()

    def _forward(self) -> None:
        self._abandoned = self._silent = False
        self._ending: bytes | None = None
        self._unframed = False
        self._write_error: OSError | None = None
        fault = self._proxy.fault
        token = self.headers.get("X-Lesstests-Execution") if fault and fault.execution else None
        log = ExchangeLog() if token and fault and token != fault.execution else self._proxy.log
        sent_ns = log.request_time()
        self._trailers = Headers()
        self._upload: Upload | None = None
        try:
            body = self._read_body()
        except (OSError, ValueError, OverflowError) as error:
            log.fail(f"{self._label()}: unreadable request body: {error}", sent_ns)

            # The rest of a broken body is still on the connection, so it can't carry another request.
            self.close_connection = True
            with contextlib.suppress(OSError):
                self.send_error(400, "Unreadable request body")
            return
        upload = self._upload
        request = self._request(Body(body))
        if self._websocket and not self._streams:
            log.fail(f"{self._label()}: WebSocket upgrades are not supported", sent_ns)
            self.send_error(501, "WebSocket upgrades are not supported")
            return

        # A plan may change the request here. The log then holds the request as it went on to the service.
        wire = self._wired()
        passage = wire.outgoing(request) if wire is not None else None
        request = passage.sent if passage is not None else request
        log.sent(request)
        try:
            response = self._send_upstream(request)
            if wire is not None and passage is not None:
                # The extra requests go out before the test gets its answer, so their order on the service is fixed.
                wire.send_extras(passage, lambda copy: self._send_upstream(copy, extra=True))
                response = wire.incoming(passage, response)
        except (OSError, http.client.HTTPException) as error:
            broken = upload.error if upload is not None else None
            log.fail(f"{self._label()}: {f'unreadable request body: {broken}' if broken else error}", sent_ns)
            if self._ending is None:
                with contextlib.suppress(OSError):
                    self.send_error(400 if broken else 502, None if broken else "Upstream service unreachable")
            else:
                # The client already has a status line. Close without pretending the body is complete.
                self.close_connection = True
                if self._unframed:
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, _RESET)
            if upload is not None:
                upload.finish()
            return
        if upload is None:
            self._deliver(log, Exchange(request, response, sent_ns))
            if isinstance(self._stream, WebSocketPipe):
                self._stream.run()
                self.close_connection = True
        elif upload.ended(0.05):
            self._deliver(log, Exchange(self._request(Body(upload.take())), response, sent_ns))
            upload.finish()
        else:
            # The API answered early. The test may wait for that before it sends the rest, so the row comes last.
            self._deliver(log, Exchange(request, response, sent_ns), keep=False)
            upload.finish()
            self._keep(Exchange(self._request(Body(upload.take())), response, sent_ns))
        if upload is not None and not upload.complete:
            self.close_connection = True

    def _deliver(self, log: "ExchangeLog", exchange: Exchange, *, keep: bool = True) -> None:
        fault = self._proxy.fault
        response = self._keep(exchange) if keep else exchange.response
        if self._abandoned:
            self.close_connection = True
            return
        matched = fault if fault and fault.execution and fault.hit and fault.hit.exchange is exchange else None
        try:
            if self._write_error is not None:
                raise self._write_error
            if self._ending is not None:
                self.wfile.write(self._ending)
            else:
                self._send_response(response, matched)
        except OSError as error:
            # A client that went silent halfway may only have stopped sending, so this write shows that it left.
            if not self._silent:
                log.fail(f"{self._label()}: response write failed: {error}", exchange.sent_ns, answered=True)
            self.close_connection = True
            return
        if matched:
            matched.sent = True

    def _wired(self) -> WireSession | None:
        return self._proxy.wire

    def _send_status(self, status: int, reason: str, headers: Headers) -> None:
        """Start an answer. Only 101 and 426 keep Upgrade, since it names the next protocol there."""
        self.send_response_only(status, reason)
        if status in (101, 426) and (upgrade := headers.get("Upgrade")):
            self.send_header("Upgrade", upgrade)
            self.send_header("Connection", "Upgrade")

    def _send_response(self, response: HttpResponse, matched: ProxyFault | None) -> None:

        # The plain send_response adds its own Server and Date, which would double the upstream ones.
        self._send_status(response.status, response.reason, response.headers)
        if matched:
            self.send_header("X-Lesstests-Execution", matched.receipt)
        if response.status >= 200:
            self._send_close()
        if self.command == "HEAD" or response.status in (204, 304) or 100 <= response.status < 200:
            for key, value in response.headers.without(*HOP_BY_HOP).pairs:
                self.send_header(key, value)
            self.end_headers()
            return
        for key, value in response.headers.without(*HOP_BY_HOP, "content-length").pairs:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(response.body.data)))
        self.end_headers()
        self.wfile.write(response.body.data)

    def __getattr__(self, name: str) -> Callable[[], None]:
        """Forward every method, since an API may use names such as LIST or QUERY.

        Returns:
            The handler for a method that is a legal token.

        Raises:
            AttributeError: If the name is not a method to forward.
        """
        if name != "do_CONNECT" and re.fullmatch(r"do_[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
            return self._forward
        raise AttributeError(name)

    def end_headers(self) -> None:
        """Tell an HTTP/1.0 client that its connection stays open, or it waits for the end."""
        if self._old and not self.close_connection:
            self.send_header("Connection", "keep-alive")
        super().end_headers()

    @property
    def _old(self) -> bool:
        return self.request_version < "HTTP/1.1"

    def _label(self) -> str:
        """Name the request in an error message.

        Returns:
            The method and target.
        """
        return safe_message(f"{self.command} {self.path}")

    @staticmethod
    def _origin_form(target: str) -> str:
        """Turn `https://host/a?b` into `/a?b`, the form RESTCov reads.

        Returns:
            The path with its query.
        """
        if not target.lower().startswith(("http://", "https://")):
            return target
        parts = urlsplit(target)
        path = parts.path or "/"
        return f"{path}?{parts.query}" if "?" in target.partition("#")[0] else path

    def _request(self, body: Body) -> HttpRequest:
        """Build the request as it goes upstream and into the log.

        Returns:
            The request.
        """
        target = self._origin_form(self.path)

        # Without a path, OPTIONS asks about the whole server (RFC 9112, 3.2.4).
        if self.command == "OPTIONS" and re.fullmatch(r"https?://[^/?#]+", self.path, re.I):
            target = "*"
        headers = Headers(tuple(self.headers.items()))
        if self._old and headers.get("Host") is None:
            # The request goes on as HTTP/1.1, which needs a Host.
            host, port = self.connection.getsockname()[:2]
            called = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
            headers = Headers((("Host", urlsplit(self.path).netloc.rpartition("@")[2] or called), *headers.pairs))
        return HttpRequest(self.command, target, headers, body)

    def _keep(self, exchange: Exchange) -> HttpResponse:
        """Store the response the client receives.

        Returns:
            The response to forward after recording any edit.
        """
        response = self._proxy.response(exchange)
        self._proxy.log.add(Exchange(exchange.request, response, exchange.sent_ns))
        return response

    def _connect(self) -> http.client.HTTPConnection:
        """Open a fresh connection to where the request goes.

        Returns:
            The connection, not yet connected.
        """
        server = cast("_ProxyServer", self.server)
        upstream = server.upstream
        if isinstance(upstream, HttpsUpstream):
            secure = _HttpsConnection(upstream.host, upstream.port, context=upstream.context)
            return secure.limit(server.timeout)
        return _HttpConnection(upstream.host, upstream.port).limit(server.timeout)

    def _send_upstream(self, request: HttpRequest, *, extra: bool = False) -> HttpResponse:
        upstream = self.server.upstream if isinstance(self.server, _ProxyServer) else None
        connection = self._connect()
        try:
            if isinstance(upstream, HttpsUpstream):
                try:
                    response = self._talk(connection, upstream.request(request), extra=extra)
                except (OSError, http.client.HTTPException) as error:
                    upstream.failed(error)
                    raise
                upstream.check(response)
                return response
            return self._talk(connection, request, extra=extra)
        finally:
            connection.close()

    def handle_expect_100(self) -> bool:
        """Leave the decision to the API, unless the whole body is needed first.

        Returns:
            True, since the request always goes on.
        """
        return self._streams or super().handle_expect_100()

    @property
    def _streams(self) -> bool:
        """Whether a body can go on in parts. One TLS connection cannot read and write in two threads."""
        remote = isinstance(self.server, _ProxyServer) and isinstance(self.server.upstream, HttpsUpstream)
        return not (remote or self._proxy.buffer_response or isinstance(self.connection, ssl.SSLSocket))

    @property
    def _websocket(self) -> bool:
        return (self.headers.get("Upgrade") or "").strip().lower() == "websocket"

    def _talk(self, connection: http.client.HTTPConnection, request: HttpRequest, *, extra: bool) -> HttpResponse:
        """Send one request on a connection and read the whole answer.

        Returns:
            The answer.

        Raises:
            HTTPException: If the API switches protocols without a WebSocket request.
        """
        connection.putrequest(request.method, request.target, skip_host=True, skip_accept_encoding=True)
        for key, value in request.headers.without(*HOP_BY_HOP, "content-length", "x-lesstests-execution").pairs:
            connection.putheader(key, value)
        if "trailers" in (request.headers.get("TE") or "").lower():
            connection.putheader("TE", "trailers")
            connection.putheader("Connection", "TE")
        if self._websocket:
            connection.putheader("Upgrade", self.headers["Upgrade"])
            for option in ",".join(self.headers.get_all("Connection", [])).split(","):
                if option.strip().lower() == "upgrade":
                    connection.putheader("Connection", option.strip())
        if connection.sock is None:
            connection.connect()

        # An API may answer and hang up before it read everything. Its answer is still there to read.
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self._send_body(connection, request)
        trailers = bytearray()
        informed = None if extra or self._old else self._send_response
        waits = self._upload is not None and "Expect" in self.headers
        connection.response_class = partial(_Answer, trailers, informed, asked=waits)  # pyright: ignore[reportAttributeAccessIssue]
        upstream = cast(socket.socket, connection.sock)
        with connection.getresponse() as answer:
            headers = Headers(tuple(answer.getheaders()))
            if answer.status == 101:
                if not self._websocket or self._upload is not None:
                    raise http.client.HTTPException("Protocol upgrades are not supported")

                # Without its reader the answer cannot close the connection that the WebSocket needs.
                reader, answer.fp = answer.fp, None  # pyright: ignore[reportAttributeAccessIssue]
                self._register(WebSocketPipe(self.connection, cast(BufferedReader, self.rfile), upstream, reader))
                body = b""
            elif request.method == "HEAD" or answer.status in (204, 304):
                body = b""
            elif self._proxy.buffer_response:
                body = answer.read()
            else:
                body = self._relay(answer, headers, trailers, upstream)
            return HttpResponse(answer.status, answer.reason, headers, Body(body))

    def _send_body(self, connection: http.client.HTTPConnection, request: HttpRequest) -> None:
        """Send the body framed the way the test sent it, since some APIs refuse chunks or need a length."""
        data = request.body.data
        length = request.headers.get("Content-Length")
        chunked = request.headers.get("Transfer-Encoding") is not None
        if chunked:
            connection.putheader("Transfer-Encoding", "chunked")
            if self.headers.get("Trailer"):
                connection.putheader("Trailer", ", ".join(self.headers.get_all("Trailer", [])))
        elif self._upload is not None and length is not None:
            connection.putheader("Content-Length", length.partition(",")[0].strip())
        elif data or length is not None:
            connection.putheader("Content-Length", str(len(data)))
        if self._upload is not None:
            connection.endheaders()
            self._upload.start(connection.sock, chunked=chunked)
        elif chunked:
            connection.endheaders()
            part = b"%x\r\n%s\r\n" % (len(data), data) if data else b""
            lines = "".join(f"{name}: {value}\r\n" for name, value in self._trailers.pairs)
            connection.send(part + b"0\r\n" + lines.encode("latin-1") + b"\r\n")
        else:
            connection.endheaders(data or None)

    def _send_close(self) -> None:
        """Keep a client from sending its next request into a connection that ends or has an unfinished upload."""
        if self.close_connection or (self._upload is not None and not self._upload.ended(0)):
            self.send_header("Connection", "close")

    def _register(self, stream: _Stream | WebSocketPipe) -> None:
        """Let the server end this stream when the recording stops."""
        with self._proxy.changed:
            self._stream = stream
            self._proxy.streams.add(stream)
            if self._proxy.stopping:
                stream.stop()

    def _relay(
        self, answer: http.client.HTTPResponse, headers: Headers, trailers: bytearray, upstream: socket.socket
    ) -> bytes:
        """Forward available data while keeping a copy for the recording.

        Returns:
            The full body without chunk framing.

        Raises:
            IncompleteRead: If the service ends a fixed length answer early.
            HTTPException: If a stream breaks after the client got its status line.
        """
        # Keep the usual buffered path for a reply that fits in the first read. This also lets us
        # report an immediate disconnect as a 502 before committing the status to the client.
        first = b""
        if answer.length is not None and answer.headers.get_content_type() != "text/event-stream":
            if not answer.length:
                return b""
            if self._arrived(answer, upstream):
                first = answer.read1(65536)
                if not answer.length:
                    return first
                if not first or (self._arrived(answer, upstream) and not answer.fp.peek(1)):
                    raise http.client.IncompleteRead(first, answer.length)

        stream = _Stream(self.connection, answer)
        self._register(stream)
        self._ending = b""
        chunked = answer.chunked and not self._old
        if not chunked and answer.length is None:
            self._unframed = self.close_connection = True
        self._send_status(answer.status, answer.reason, headers)
        self._send_close()
        for key, value in headers.without(*HOP_BY_HOP, "content-length").pairs:
            self.send_header(key, value)
        if chunked:
            self.send_header("Transfer-Encoding", "chunked")
            for key, value in headers.pairs:
                if key.lower() == "trailer":
                    self.send_header(key, value)
        elif answer.length is not None:
            self.send_header("Content-Length", str(answer.length + len(first)))
        try:
            self.end_headers()
        except OSError as error:
            self._write_error = error
        data = bytearray(first)
        self._write_part(first)
        try:
            while answer.length != 0 and (part := answer.read1(65536)):
                data.extend(part)
                # Record before sending the final bytes that release a waiting test.
                if answer.length == 0:
                    self._ending = part
                elif chunked:
                    self._write_part(f"{len(part):x}\r\n".encode() + part + b"\r\n")
                else:
                    self._write_part(part)
        except (OSError, http.client.IncompleteRead) as error:
            if not stream.cut:
                raise http.client.HTTPException(f"Interrupted upstream stream: {error}") from error
        # A length shows that a part is missing. An open stream has no such end, so its row stays normal.
        if stream.cut and answer.length:
            got = len(data)
            raise http.client.HTTPException(f"The answer stopped after {got} of {got + answer.length} bytes")
        self._silent = stream.deadline is not None
        if stream.cut or self._write_error is not None:
            self._abandoned = True
            return bytes(data)
        if answer.length:
            raise http.client.IncompleteRead(bytes(data), answer.length)
        if chunked:
            self._ending = b"0\r\n" + bytes(trailers) + b"\r\n"
        return bytes(data)

    @staticmethod
    def _arrived(answer: http.client.HTTPResponse, upstream: socket.socket) -> bool:
        """Give the body a moment to arrive, so a slow one does not hold back its headers.

        Returns:
            True if a read returns at once with data or with the end of the connection.
        """
        # Some of the body can already sit in the buffer, where a selector cannot see it.
        limit = upstream.gettimeout()
        upstream.settimeout(0)
        try:
            with contextlib.suppress(ssl.SSLWantReadError):
                if answer.fp.peek(1):
                    return True
        finally:
            upstream.settimeout(limit)
        with selectors.DefaultSelector() as selector:
            selector.register(upstream, selectors.EVENT_READ)
            return bool(selector.select(0.02))

    def _write_part(self, data: bytes) -> None:
        # A client may stop after one event. Finish reading a finite reply for the recording.
        if data and self._write_error is None:
            try:
                self.wfile.write(data)
            except OSError as error:
                self._write_error = error
                if isinstance(self._stream, _Stream):
                    self._stream.failed = True

    def _read_body(self) -> bytes:
        """Read a body that is already there. A slow or large one goes on while it still arrives.

        Returns:
            The bytes so far. The upload takes care of the rest.
        """
        # Nearly every body follows its headers at once, and then one thread is enough.
        self._patience = time.monotonic() + (0 if "Expect" in self.headers else 0.05) if self._streams else None
        parts, data = self._body_parts(), bytearray()
        for part in parts:
            data += part or b""
            if self._patience is not None and (part is None or len(data) > 4 << 20):
                self._patience = None
                self._upload = Upload(parts, bytes(data), self.connection, lambda: self._trailers)
                break
        return bytes(data)

    def _ready(self) -> bool:
        """Check that a read returns without a long wait.

        Returns:
            True if the client sent more or closed, or if there is no limit on the wait.
        """
        if self._patience is None:
            return True
        self.connection.settimeout(0)
        try:
            if cast(BufferedReader, self.rfile).peek(1):
                return True
        finally:
            self.connection.settimeout(None)
        return bool(select.select([self.connection], [], [], max(0, self._patience - time.monotonic()))[0])

    def _body_parts(self) -> Iterator[bytes | None]:
        """Yield the body as it arrives, and None each time before a read that would take long.

        Raises:
            ValueError: If the framing is broken or unclear, or the client stops too early.
        """
        encodings = self.headers.get_all("Transfer-Encoding")
        if encodings:
            if len(encodings) != 1 or encodings[0].strip().lower() != "chunked":
                raise ValueError("Unsupported transfer encoding")
            yield from self._chunks()
            return
        values = ",".join(self.headers.get_all("Content-Length", ["0"])).split(",")
        lengths = {value.strip() for value in values}
        length = lengths.pop()
        if lengths or not length.isascii() or not length.isdecimal():
            raise ValueError("Invalid content length")
        yield from self._exact(int(length))

    def _exact(self, left: int) -> Iterator[bytes | None]:
        while left:
            if not self._ready():
                yield None
            part = cast(BufferedReader, self.rfile).read1(min(left, 1 << 20))
            if not part:
                raise ValueError("Incomplete request body")
            left -= len(part)
            yield part

    def _chunks(self) -> Iterator[bytes | None]:
        while True:
            if not self._ready():
                yield None
            line = self.rfile.readline().partition(b";")[0].strip()
            if not line or line.strip(b"0123456789abcdefABCDEF"):
                raise ValueError("Invalid chunk size")
            size = int(line, 16)
            if size == 0:
                if self.headers.get("Trailer"):
                    self._trailers = self._declared_trailers()
                else:
                    self._skip_trailers()
                return
            yield from self._exact(size)

            # Node sends the end of a chunk together with the next one.
            if not self._ready():
                yield None
            if self.rfile.readline(2) != b"\r\n":
                raise ValueError("Missing chunk terminator")

    def _declared_trailers(self) -> Headers:
        declared = {name.strip().lower() for line in self.headers.get_all("Trailer", []) for name in line.split(",")}
        pairs: list[tuple[str, str]] = []
        while (line := self.rfile.readline(65537)) != b"\r\n":
            name, colon, value = line.removesuffix(b"\r\n").decode("latin-1").partition(":")
            if not line.endswith(b"\r\n") or len(line) > 65536 or not colon or "\r" in value or "\n" in value:
                raise ValueError("Invalid request trailer")
            if name.lower() in declared and name.isascii() and all(32 < ord(char) < 127 for char in name):
                pairs.append((name, value.strip()))
        return Headers(tuple(pairs)).without(*HOP_BY_HOP, "host", "content-length", "x-lesstests-execution")

    def _skip_trailers(self) -> None:
        """Read the trailer headers up to the blank line, so the next request starts clean.

        Raises:
            ValueError: If the upload ends before the blank line.
        """
        while (line := self.rfile.readline()) != b"\r\n":
            if not line:
                raise ValueError("Incomplete chunk trailers")


class _PlainHandler(_ForwardingHandler):
    """Accept plain HTTP after CONNECT without opening a socket to the requested host."""

    _tunnel = False

    def _send_upstream(self, request: HttpRequest, *, extra: bool = False) -> HttpResponse:
        response = super()._send_upstream(request, extra=extra)

        # A client with a proxy setting sends full addresses, and then every link leads back here.
        links = self.server.links if isinstance(self.server, _ProxyServer) else None
        if links is not None and not self._tunnel and self.path.startswith("/"):
            links.check(response)
        return response

    def do_CONNECT(self) -> None:  # noqa: N802
        """Acknowledge the tunnel and leave the buffered HTTP requests to the normal request loop."""
        authority = re.fullmatch(r"(?:[a-zA-Z0-9._-]+|\[[a-fA-F0-9:.]+\]):([0-9]{1,5})", self.path)
        if self._tunnel or not authority or not 1 <= int(authority[1]) <= 65535:
            self.send_error(400, "Expected one CONNECT to host:port")
            return
        if "Transfer-Encoding" in self.headers or any(n != "0" for n in self.headers.get_all("Content-Length", [])):
            self.send_error(400, "CONNECT cannot have a body")
            return
        self._tunnel = True
        self.close_connection = False
        self.send_response_only(200, "Connection Established")
        self.end_headers()

    def handle_one_request(self) -> None:
        """Reject a TLS handshake before the HTTP parser waits for a newline."""
        if self._tunnel and cast(BufferedReader, self.rfile).peek(1).startswith(b"\x16"):
            self.close_connection = True
            self._proxy.log.fail("CONNECT only supports plain HTTP. TLS was refused.")
            # A fatal TLS access_denied alert gives the client a reason it can read.
            self.wfile.write(b"\x15\x03\x03\x00\x02\x02\x31")
            return
        super().handle_one_request()


class _LoopbackHandler(_PlainHandler):
    """Choose one numeric loopback address per request or CONNECT tunnel."""

    _destination: Address

    @staticmethod
    def _address(authority: str) -> Address:
        match = re.fullmatch(r"(?:\[([a-fA-F0-9:.]+)\]|([a-zA-Z0-9.]+))(?::([0-9]{1,5}))?", authority)
        if not match or not 1 <= (port := int(match[3] or 80)) <= 65535:
            raise ValueError("Invalid host or port.")
        return Address(match[1] or match[2], port).loopback()

    def _check_destination(self) -> None:
        if self._tunnel:
            if not self.path.startswith("/") or self.path.startswith("//"):
                raise ValueError("Expected a path inside CONNECT.")
        elif self.command == "CONNECT":
            self._destination = self._address(self.path)
        else:
            try:
                url = urlsplit(self.path)
            except ValueError as error:
                raise ValueError("Invalid absolute URL.") from error
            if url.scheme != "http" or not url.netloc or "#" in self.path:
                raise ValueError("Expected an absolute HTTP URL.")
            self._destination = self._address(url.netloc)
        target = self._destination
        if (target.host, target.port) == self._proxy.server_address[:2]:
            raise ValueError("Cannot forward to the proxy itself.")
        hosts = self.headers.get_all("Host", [])
        if len(hosts) > 1 or (hosts and self._address(hosts[0]) != target):
            raise ValueError("Host does not match the destination.")

    def parse_request(self) -> bool:
        """Check the target before reading a body or accepting CONNECT.

        Returns:
            Whether the request can go to the requested local server.
        """
        if not super().parse_request():
            return False
        try:
            self._check_destination()
        except ValueError as error:
            message = f"any-local refused the request. {error}"
            self._proxy.log.fail(message)
            self.send_error(403, message)
            return False
        del self.headers["Proxy-Authorization"]
        return True

    def _connect(self) -> http.client.HTTPConnection:
        return _HttpConnection(self._destination.host, self._destination.port).limit(None)


class _ProxyServer(_LoggingServer):
    def __init__(
        self, listen: Address, upstream: Address | HttpsUpstream, log: "ExchangeLog", timeout: float | None
    ) -> None:
        super().__init__(listen, _PlainHandler, log)
        self.upstream = upstream
        self.links = LocalLinks(upstream.host, upstream.port) if isinstance(upstream, Address) else None
        self.timeout = timeout


class _InterceptingServer(_LoggingServer):
    def __init__(
        self,
        listen: Address,
        log: "ExchangeLog",
        authority: CertificateAuthority,
        passthrough: frozenset[str],
        redactor: Redactor,
        upstream_context: ssl.SSLContext,
    ) -> None:
        super().__init__(listen, _ConnectHandler, log)
        self.authority = authority
        self.passthrough = passthrough
        self.redactor = redactor
        self.upstream_context = upstream_context


class _TunnelHandler(_ForwardingHandler):
    """Serves the requests inside one CONNECT tunnel, after the proxy took over its TLS."""

    def __init__(
        self, connection: ssl.SSLSocket, client: tuple[str, int], server: _InterceptingServer, host: str, port: int
    ) -> None:
        # The base constructor serves the whole connection, so the target has to be known before it runs.
        self._host = host
        self._port = port
        self._open: http.client.HTTPConnection | None = None
        try:
            super().__init__(connection, client, server)
        finally:
            if self._open is not None:
                self._open.close()

    @property
    def _intercepting(self) -> _InterceptingServer:
        return cast("_InterceptingServer", self.server)

    def handle(self) -> None:
        """Serve requests until the client goes. A JVM that exits drops its TLS without a goodbye, which is fine."""
        with contextlib.suppress(ConnectionResetError, BrokenPipeError, ssl.SSLError):
            super().handle()

    @property
    def _authority(self) -> str:
        host = f"[{self._host}]" if ":" in self._host else self._host
        return host if self._port == 443 else f"{host}:{self._port}"

    def _label(self) -> str:
        return f"{self.command} https://{self._authority}{self._origin_form(self.path)}"

    def _request(self, body: Body) -> HttpRequest:
        headers = Headers(tuple(self.headers.items()))
        if headers.get("Host") is None:
            headers = Headers((("Host", self._authority), *headers.pairs))
        return HttpRequest(self.command, self._origin_form(self.path), headers, body)

    def _keep(self, exchange: Exchange) -> HttpResponse:
        if self._host.lower() in self._intercepting.passthrough:
            return exchange.response
        response = self._proxy.response(exchange)
        self._proxy.log.add(self._intercepting.redactor.apply(Exchange(exchange.request, response, exchange.sent_ns)))
        return response

    def _wired(self) -> WireSession | None:
        # The recording leaves out a passthrough host, so a plan must not count or change its requests either.
        return None if self._host.lower() in self._intercepting.passthrough else self._proxy.wire

    def _connect(self) -> http.client.HTTPConnection:
        context = self._intercepting.upstream_context
        return _HttpsConnection(self._host, self._port, context=context).limit(60)

    @staticmethod
    def _stale(connection: http.client.HTTPConnection) -> bool:
        """Check the idle socket before sending anything the service could act on.

        Returns:
            True if the connection closed or has unexpected data after a complete response.
        """
        if connection.sock is None or connection.sock.fileno() < 0:
            return True
        with selectors.DefaultSelector() as selector:
            selector.register(connection.sock, selectors.EVENT_READ)
            return bool(selector.select(0))

    def _send_upstream(self, request: HttpRequest, *, extra: bool = False) -> HttpResponse:
        """Reuse one upstream connection per tunnel, so every request doesn't pay for a new TLS handshake.

        Returns:
            The answer.

        Raises:
            RemoteDisconnected: If a write or a fresh connection closes before it answers.
            ConnectionResetError: If a write or a fresh connection is reset.
            BrokenPipeError: If a write or a fresh connection breaks while sending.
        """
        if self._open is not None and self._stale(self._open):
            self._open.close()
            self._open = None
        reused = self._open is not None
        if self._open is None:
            self._open = self._connect()
        try:
            return self._talk(self._open, request, extra=extra)
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            self._open.close()
            self._open = None
            if not reused or request.method not in ("GET", "HEAD", "OPTIONS"):
                raise

            # The service may have applied a write before disconnecting. Only retry reads.
            self._open = self._connect()
            return self._talk(self._open, request, extra=extra)


class _ConnectHandler(BaseHTTPRequestHandler):
    """Answers CONNECT and takes over the TLS of the tunnel. Plain proxy requests are not supported."""

    protocol_version = "HTTP/1.1"

    @property
    def _intercepting(self) -> _InterceptingServer:
        return cast("_InterceptingServer", self.server)

    def log_message(self, format: str, *args: object) -> None:
        """Keep the console quiet."""

    def do_CONNECT(self) -> None:  # noqa: N802
        """Open the tunnel, show the client a certificate for the host and serve the requests inside."""
        host, _, port = self.path.rpartition(":")
        if not host or not port.isdigit():
            self.send_error(400, "CONNECT needs host:port")
            return
        host = host.strip("[]")
        self.send_response_only(200, "Connection Established")
        self.end_headers()
        self.close_connection = True
        try:
            tunnel = self._intercepting.authority.server_context(host).wrap_socket(self.connection, server_side=True)
        except (ssl.SSLError, OSError) as error:
            self._intercepting.log.fail(f"CONNECT {self.path}: TLS handshake failed: {error}")
            return
        try:
            _TunnelHandler(tunnel, self.client_address, self._intercepting, host, int(port))
        finally:
            with contextlib.suppress(OSError):
                tunnel.shutdown(socket.SHUT_RDWR)
            tunnel.close()

    def _refuse(self) -> None:
        self.send_error(501, "Only CONNECT tunnels are supported")

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse  # noqa: N815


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


class Proxy:
    """Runs a logging server in a background thread. Subclasses say which server, a reverse or an intercepting one."""

    def __init__(self, listen: Address, fault: ProxyFault | None = None) -> None:
        """Set up the proxy without opening the port yet."""
        self._listen = listen
        self.log = ExchangeLog()
        self._fault = fault
        self._server: _LoggingServer | None = None
        self._thread: threading.Thread | None = None

    def _make_server(self) -> _LoggingServer:
        """Build the server that listens on the port.

        Returns:
            The server.
        """
        raise NotImplementedError

    def arm(self, fault: ProxyFault | None) -> None:
        """Select the fault for a running proxy."""
        if self._server is not None:
            if fault is not None:
                self.log = self._server.log = ExchangeLog()
            self._server.fault = fault

    def wire(self, session: WireSession | None) -> None:
        """Select the plan that changes the requests of the next test run, or None to pass them on unchanged."""
        if self._server is not None:
            self._server.wire = session

    def start(self) -> None:
        """Open the port and serve in a background thread."""
        self._server = self._make_server()
        self._server.fault = self._fault
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, name="lesstests-proxy", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Close the port and wait for the thread."""
        if self._server is not None:
            self._server.shutdown()
            self._server.stop_streams()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join()
        self._server = None
        self._thread = None

    @property
    def port(self) -> int:
        """The port the proxy really listens on, which differs from the asked one only when that was 0.

        Raises:
            RuntimeError: If the proxy is not running.
        """
        if self._server is None:
            raise RuntimeError("The proxy is not running")
        return self._server.server_address[1]

    def __enter__(self) -> Self:
        """Start the proxy.

        Returns:
            The running proxy.
        """
        self.start()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        """Stop the proxy."""
        self.stop()


class LoopbackProxy(Proxy):
    """Serve only loopback clients and connect only to numeric loopback addresses."""

    def __init__(self, listen: Address) -> None:
        """Check the listener before opening a recording."""
        super().__init__(listen.loopback())

    def _make_server(self) -> _LoggingServer:
        return _LoggingServer(self._listen, _LoopbackHandler, self.log)


class RecordingProxy(Proxy):
    """A reverse proxy that sits on the port the tests call and records every exchange.

    Example: the tests call `localhost:8081`, so the proxy listens there and forwards to the service on 8082.
    """

    def __init__(
        self,
        listen: Address,
        upstream: Address | HttpsUpstream,
        timeout: float | None = 60.0,
        fault: ProxyFault | None = None,
    ) -> None:
        """Set up the proxy without opening the port yet. `timeout` limits each read of an answer, None waits."""
        super().__init__(listen, fault)
        self._upstream = upstream
        self._timeout = timeout

    def _make_server(self) -> _LoggingServer:
        return _ProxyServer(self._listen, self._upstream, self.log, self._timeout)


class InterceptingProxy(Proxy):
    """A forward proxy for HTTPS that reads inside each tunnel, for tests that call a live API by its real name.

    The tests trust a private CA, so the proxy can show them its own certificate for any host. Requests to a
    `passthrough` host are forwarded but never logged, and the `REDACTED_HEADERS` are hidden in the log.
    """

    REDACTED_HEADERS = frozenset({"authorization", "cookie", "set-cookie"})

    def __init__(
        self,
        listen: Address,
        authority: CertificateAuthority,
        passthrough: frozenset[str] = frozenset(),
        upstream_context: ssl.SSLContext | None = None,
        fault: ProxyFault | None = None,
    ) -> None:
        """Set up the proxy without opening the port yet."""
        super().__init__(listen, fault)
        self._authority = authority
        self._passthrough = frozenset(host.lower() for host in passthrough)
        self._redactor = Redactor(self.REDACTED_HEADERS)
        self._upstream_context = upstream_context or ssl.create_default_context()

    def _make_server(self) -> _LoggingServer:
        return _InterceptingServer(
            self._listen, self.log, self._authority, self._passthrough, self._redactor, self._upstream_context
        )

    def jvm_settings(self, truststore: Path, password: str) -> JvmSettings:
        """Tell a test JVM to send RestAssured through this proxy and trust its CA.

        A fixed port is known before the proxy starts. Port 0 needs a running proxy to learn the real one.

        Returns:
            The settings, with the port the proxy listens on.
        """
        return JvmSettings(
            properties={
                "lesstests.proxy.host": self._listen.host,
                "lesstests.proxy.port": str(self._listen.port or self.port),
                "lesstests.truststore": str(truststore),
                "lesstests.truststore.password": password,
            },
            listeners=(MavenProject.LISTENER,),
        )
