"""Pass a request on to the API and its answer back to the test."""

import contextlib
import http.client
import re
import selectors
import socket
import ssl
import time
from collections.abc import Callable
from functools import partial
from io import BufferedReader, BytesIO
from typing import cast

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.faults.fault_injector import ProxyFault
from lesstests.record.address import Address
from lesstests.record.connection import HOP_BY_HOP, _Answer, _HttpConnection, _HttpsConnection
from lesstests.record.log import ExchangeLog
from lesstests.record.request import _RequestHandler
from lesstests.record.server import _RESET, _LoggingServer, _Stream
from lesstests.record.upload import Upload
from lesstests.record.upstream import HttpsUpstream, LocalLinks
from lesstests.record.websocket import WebSocketPipe
from lesstests.wire.session import WireSession


class _ForwardingHandler(_RequestHandler):
    """Passes one request on to the upstream and hands the exchange to the proxy."""

    protocol_version = "HTTP/1.1"
    # Headers and body can be separate writes. Waiting for the header ACK stalls persistent clients.
    disable_nagle_algorithm = True

    _stream: _Stream | WebSocketPipe | None = None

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
        self._abandoned = self._silent = self._told = False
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
        body = response.body.data
        self.send_header("Content-Length", str(len(body)))

        # A client can act between two writes. Only the start is copied, since a body can be large.
        self.wfile.write(self._finish_headers() + body[:65536])
        if len(body) > 65536:
            self.wfile.write(memoryview(body)[65536:])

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

    def _finish_headers(self) -> bytes:
        """End the headers without sending them.

        Returns:
            The status line and the headers.
        """
        output, self.wfile = self.wfile, BytesIO()
        try:
            self.end_headers()
            return self.wfile.getvalue()
        finally:
            self.wfile = output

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
        if self._streams and self._upload is None and not extra:
            self._await_answer(upstream)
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

    def _await_answer(self, upstream: socket.socket) -> None:
        """Wait for data from the API. It hears it when the client stops sending meanwhile.

        Raises:
            TimeoutError: If the API stays silent longer than its limit.
        """
        with selectors.DefaultSelector() as selector:
            selector.register(upstream, selectors.EVENT_READ)
            selector.register(self.connection, selectors.EVENT_READ)
            limit = upstream.gettimeout()
            deadline = None if limit is None else time.monotonic() + limit
            while ready := selector.select(None if deadline is None else max(0, deadline - time.monotonic())):
                if any(key.fileobj is upstream for key, _ in ready):
                    return
                selector.unregister(self.connection)
                try:
                    ended = not self.connection.recv(1, socket.MSG_PEEK)
                except OSError:
                    ended = True

                # The client may have left or may only be done sending. The API has to judge that, as without a proxy.
                if ended:
                    self._told = True
                    with contextlib.suppress(OSError):
                        upstream.shutdown(socket.SHUT_WR)
        raise TimeoutError("timed out")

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
        head = self._finish_headers()
        data = bytearray(first)

        listens = self._streams and self._upload is None and not self._told
        waiting = selectors.DefaultSelector()
        waiting.register(upstream, selectors.EVENT_READ)
        try:
            # An API often sends its headers and first part together. They stay together if that part is here now.
            if first or not self._starts(answer, upstream):
                self._write_part(head + first)
                head = b""
            while answer.length != 0:
                if listens and not self._told and not waiting.select(0) and not self._holds(answer, upstream):
                    self._await_answer(upstream)
                if not (part := answer.read1(65536)):
                    break
                data.extend(part)
                # Record before sending the final bytes that release a waiting test.
                if answer.length == 0:
                    self._ending = head + part
                elif chunked:
                    self._write_part(head + f"{len(part):x}\r\n".encode() + part + b"\r\n")
                else:
                    self._write_part(head + part)
                head = b""
        except (OSError, http.client.IncompleteRead) as error:
            if not stream.cut and not (listens and self._told):
                raise http.client.HTTPException(f"Interrupted upstream stream: {error}") from error
            stream.stop()
        finally:
            waiting.close()
            self._write_part(head)

        # An API that stops since its client left halfway cut the answer, as the proxy does after a second.
        if listens and self._told and answer.length:
            stream.stop()

        # A length shows that a part is missing. An open stream has no such end, so its row stays normal.
        if stream.cut and answer.length:
            got = len(data)
            raise http.client.HTTPException(f"The answer stopped after {got} of {got + answer.length} bytes")
        self._silent = stream.deadline is not None or (listens and self._told)
        if stream.cut or self._write_error is not None:
            self._abandoned = True
            return bytes(data)
        if answer.length:
            raise http.client.IncompleteRead(bytes(data), answer.length)
        if chunked:
            self._ending = b"0\r\n" + bytes(trailers) + b"\r\n"
        return bytes(data)

    def _starts(self, answer: http.client.HTTPResponse, upstream: socket.socket) -> bool:
        """Look whether the first part of the body is here, without waiting for it.

        Returns:
            True if a read returns data at once.
        """
        # An upload still writes to this connection in its own thread, and a look changes the time limit of both.
        held = self._peek(answer, upstream) if self._upload is None else b""
        if not answer.chunked:
            return bool(held)

        # A read waits for the whole size line of a chunk and then for data. The size 0 ends the body.
        size, _, data = held.partition(b"\n")
        return bool(data and size.partition(b";")[0].strip(b" \t\r0"))

    @staticmethod
    def _peek(answer: http.client.HTTPResponse, upstream: socket.socket) -> bytes:
        """Look at the next bytes of the answer without waiting. A selector cannot see what was read before.

        Returns:
            The bytes in the buffer, or nothing if none are here.
        """
        limit = upstream.gettimeout()
        upstream.settimeout(0)
        try:
            return answer.fp.peek(1)
        except ssl.SSLWantReadError:
            return b""
        finally:
            upstream.settimeout(limit)

    @classmethod
    def _holds(cls, answer: http.client.HTTPResponse, upstream: socket.socket) -> bool:
        """Look for data that was read before but not used.

        Returns:
            True if a read has something to start with.
        """
        held = cls._peek(answer, upstream)

        # Between two chunks the end of the last one is left, and a read would wait for the next.
        return bool(held) and not (answer.chunked and answer.chunk_left == 0 and held == b"\r\n")

    @classmethod
    def _arrived(cls, answer: http.client.HTTPResponse, upstream: socket.socket) -> bool:
        """Give the body a moment to arrive, so a slow one does not hold back its headers.

        Returns:
            True if a read returns at once with data or with the end of the connection.
        """
        if cls._peek(answer, upstream):
            return True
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


class _ProxyServer(_LoggingServer):
    def __init__(
        self, listen: Address, upstream: Address | HttpsUpstream, log: "ExchangeLog", timeout: float | None
    ) -> None:
        super().__init__(listen, _PlainHandler, log)
        self.upstream = upstream
        self.links = LocalLinks(upstream.host, upstream.port) if isinstance(upstream, Address) else None
        self.timeout = timeout
