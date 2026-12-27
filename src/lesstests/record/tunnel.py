"""Read the HTTPS requests inside a CONNECT tunnel."""

import contextlib
import http.client
import selectors
import socket
import ssl
from http.server import BaseHTTPRequestHandler
from typing import cast

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.address import Address
from lesstests.record.connection import _HttpsConnection
from lesstests.record.forwarding import _ForwardingHandler
from lesstests.record.log import ExchangeLog, Redactor
from lesstests.record.server import _LoggingServer
from lesstests.record.tls import CertificateAuthority
from lesstests.wire.session import WireSession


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
