"""The proxies between the tests and the API, which write down every exchange."""

import contextlib
import http.client
import re
import selectors
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import TracebackType
from typing import Self, cast
from urllib.parse import urlsplit

from lesstests.faults.faults import ProxyFault
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.address import Address
from lesstests.record.connection import CONNECT_SECONDS, HOP_BY_HOP, _HttpConnection, _HttpsConnection
from lesstests.record.forwarding import _ForwardingHandler, _PlainHandler, _ProxyServer
from lesstests.record.log import ExchangeLog, Redactor
from lesstests.record.server import _LoggingServer
from lesstests.record.tls import CertificateAuthority
from lesstests.record.upstream import HttpsUpstream
from lesstests.subject.java import JvmSettings, MavenProject
from lesstests.wire.session import WireSession

# Other modules and tests import these names from here.
__all__ = [
    "Address",
    "CONNECT_SECONDS",
    "ExchangeLog",
    "HOP_BY_HOP",
    "InterceptingProxy",
    "LoopbackProxy",
    "Proxy",
    "RecordingProxy",
    "Redactor",
    "_ForwardingHandler",
    "_LoggingServer",
    "_ProxyServer",
    "_TunnelHandler",
]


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
