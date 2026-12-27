"""The proxies between the tests and the API, which write down every exchange."""

import ssl
import threading
from pathlib import Path
from types import TracebackType
from typing import Self

from lesstests.faults.fault_injector import ProxyFault
from lesstests.record.address import Address
from lesstests.record.connection import CONNECT_SECONDS, HOP_BY_HOP
from lesstests.record.forwarding import _ForwardingHandler, _ProxyServer
from lesstests.record.log import ExchangeLog, Redactor
from lesstests.record.loopback import _LoopbackHandler
from lesstests.record.server import _LoggingServer
from lesstests.record.tls import CertificateAuthority
from lesstests.record.tunnel import _InterceptingServer, _TunnelHandler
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
