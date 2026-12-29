"""The proxy between the tests and the API. It passes every request on and hands a copy to a journal."""

import http.client
import ssl
import threading
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol, Self
from urllib.parse import urlsplit

from lesstests.http_exchange import Exchange, HttpRequest, HttpResponse

type ResponseChange = Callable[[Exchange], HttpResponse]


class TrafficJournal(Protocol):
    """Where the proxy leaves what it saw. An owner is the test that ran when a request arrived."""

    def owner(self) -> Any:
        """Name the test that runs now."""
        ...

    def add(self, owner: Any, exchange: Exchange) -> None:
        """Keep an exchange for its owner."""
        ...

    def fail(self, owner: Any, error: str) -> None:
        """Keep a request that got no full answer."""
        ...


class LocalServer(ThreadingHTTPServer):
    """An HTTP server on this machine that runs in the background inside a `with` block."""

    daemon_threads = True
    request_queue_size = 128

    def __enter__(self) -> Self:
        """Start serving.

        Returns:
            The running server.
        """
        threading.Thread(target=self.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *error: object) -> None:
        """Stop serving and free the port."""
        self.shutdown()
        self.server_close()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Stay quiet when a client leaves early, which tests with short timeouts do."""

    @property
    def url(self) -> str:
        """The address of this server."""
        return f"http://127.0.0.1:{self.server_port}"


class RecordingProxy(LocalServer):
    """Forwards to one upstream API. `change` may replace an answer before the test gets it."""

    def __init__(self, port: int, upstream: str, journal: TrafficJournal, change: ResponseChange | None = None) -> None:
        """Take the port. Port 0 picks a free one.

        Raises:
            ValueError: If the upstream is no http or https URL.
        """
        self.upstream = urlsplit(upstream if "://" in upstream else f"http://{upstream}")
        if self.upstream.scheme not in ("http", "https") or not self.upstream.hostname:
            raise ValueError(f"The upstream must be an http or https URL, not {upstream}")
        self.journal = journal
        self.change = change
        super().__init__(("127.0.0.1", port), _ForwardingHandler)

    def send(self, request: HttpRequest) -> HttpResponse:
        """Send a request to the API and read the full answer.

        Returns:
            The answer.
        """
        host, port = self.upstream.hostname or "", self.upstream.port
        if self.upstream.scheme == "https":
            connection = http.client.HTTPSConnection(host, port, context=ssl.create_default_context())
        else:
            connection = http.client.HTTPConnection(host, port)
        try:
            connection.putrequest(
                request.method,
                self.upstream.path.rstrip("/") + request.target,
                skip_host=True,
                skip_accept_encoding=True,
            )
            for name, value in request.headers:
                # A public API finds its site by the host name. A local one can put the sent name in its links.
                same = name.lower() != "host" or self.upstream.scheme == "http"
                connection.putheader(name, value if same else self.upstream.netloc)
            connection.endheaders(request.body or None)
            answer = connection.getresponse()
            headers = tuple(answer.getheaders())
            return HttpResponse(answer.status, answer.reason, headers=headers, body=answer.read())
        finally:
            connection.close()


class _ForwardingHandler(BaseHTTPRequestHandler):
    """Handles the requests of one client connection."""

    server: RecordingProxy  # pyright: ignore[reportIncompatibleVariableOverride]
    protocol_version = "HTTP/1.1"
    HOP_BY_HOP = frozenset({"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "upgrade"})

    def __getattr__(self, name: str) -> Any:
        """Handle every HTTP method the same way. The base class looks up `do_GET`, `do_POST` and so on.

        Returns:
            The method that forwards.

        Raises:
            AttributeError: If the name is no HTTP method.
        """
        if name.startswith("do_"):
            return self._forward
        raise AttributeError(name)

    def _forward(self) -> None:
        journal = self.server.journal
        owner = journal.owner()
        request = HttpRequest(self.command, self.path, headers=self._passed_on(self.headers.items()), body=self._body())
        try:
            exchange = Exchange(request, self.server.send(request))
        except (OSError, http.client.HTTPException) as error:
            journal.fail(owner, f"{request.method} {urlsplit(request.target).path}: {type(error).__name__}")
            self._answer(HttpResponse(502, "Bad Gateway", body=b"lesstests got no full answer from the API"))
            return
        journal.add(owner, exchange)
        self._answer(self.server.change(exchange) if self.server.change else exchange.response)

    def _passed_on(self, headers: Iterable[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
        """Drop the headers that belong to one connection, and give a chunked body its length.

        Returns:
            The headers for the other side.
        """
        return tuple((name, value) for name, value in headers if name.lower() not in self.HOP_BY_HOP)

    def _body(self) -> bytes:
        if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
            return self.rfile.read(int(self.headers.get("Content-Length") or 0))
        parts = []
        while size := int(self.rfile.readline().split(b";")[0], 16):
            parts.append(self.rfile.read(size))
            self.rfile.readline()
        while self.rfile.readline().strip():
            pass
        body = b"".join(parts)
        self.headers["Content-Length"] = str(len(body))
        return body

    def _answer(self, response: HttpResponse) -> None:
        self.send_response_only(response.status, response.reason)

        # The answer to HEAD names a length without a body, so that header has to stay as it is.
        bodyless = self.command == "HEAD" or response.status in (204, 304)
        for name, value in self._passed_on(response.headers):
            if bodyless or name.lower() != "content-length":
                self.send_header(name, value)
        if not bodyless:
            self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        if not bodyless:
            self.wfile.write(response.body)

    def log_message(self, format: str, *args: object) -> None:
        """Print nothing, the journal has it all."""
