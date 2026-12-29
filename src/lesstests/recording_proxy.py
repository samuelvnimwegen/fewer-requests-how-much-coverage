"""The proxy between the tests and the API. It passes every request on and hands a copy to a journal."""

import http.client
import re
import ssl
import string
import sys
import threading
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Protocol, Self
from urllib.parse import quote, urlsplit

from lesstests.http_exchange import Exchange, HttpRequest, HttpResponse

type ResponseChange = Callable[[Exchange], HttpResponse]
type EventRelay = Callable[[HttpResponse, http.client.HTTPResponse], HttpResponse]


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
        if not isinstance(sys.exception(), OSError):
            super().handle_error(request, client_address)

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
        self.context = ssl.create_default_context() if self.upstream.scheme == "https" else None
        if self.upstream.scheme not in ("http", "https") or not self.upstream.hostname or self.upstream.port == 0:
            raise ValueError(f"The upstream must be an http or https URL, not {upstream}")
        self.journal = journal
        self.change = change
        self.waiting: dict[_ForwardingHandler, tuple[Any, str]] = {}
        super().__init__(("127.0.0.1", port), _ForwardingHandler)

    def __exit__(self, *error: object) -> None:
        """Stop serving. A request that still waits for its answer counts as failed."""
        super().__exit__(*error)
        for owner, name in list(self.waiting.values()):
            self.journal.fail(owner, f"{name}: no full answer before the run ended")

    def send(self, request: HttpRequest, relay_events: EventRelay) -> HttpResponse:
        """Send a request to the API and read the full answer. An event stream goes through `relay_events`.

        Returns:
            The answer.
        """
        host, port = self.upstream.hostname or "", self.upstream.port
        if self.context:
            connection = http.client.HTTPSConnection(host, port, context=self.context)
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

            # An API may refuse a large upload before it has read all of it. Its answer is still there to read.
            with suppress(BrokenPipeError, ConnectionResetError):
                connection.endheaders(request.body or None)
            answer = connection.getresponse()
            response = HttpResponse(answer.status, answer.reason, headers=tuple(answer.getheaders()))
            if response.header("Content-Type").lower().startswith("text/event-stream"):
                return relay_events(response, answer)
            return replace(response, body=answer.read())
        finally:
            connection.close()


class _ForwardingHandler(BaseHTTPRequestHandler):
    """Handles the requests of one client connection."""

    server: RecordingProxy  # pyright: ignore[reportIncompatibleVariableOverride]
    protocol_version = "HTTP/1.1"

    # Headers and body leave in two writes. Without this the body waits 40 ms for the client to confirm the headers.
    disable_nagle_algorithm = True
    relayed = False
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
        request = self._request()
        name = f"{request.method} {urlsplit(request.target).path}"
        self.server.waiting[self] = owner, name
        try:
            if self.headers.get("Upgrade", "").lower() == "websocket":
                raise http.client.UnknownProtocol("lesstests cannot record a WebSocket")
            exchange = Exchange(request, self.server.send(request, self._relay_events))
        except (OSError, http.client.HTTPException) as error:
            journal.fail(owner, f"{name}: {error!r}")
            self._answer(HttpResponse(502, "Bad Gateway", body=f"lesstests got no full answer: {error!r}".encode()))
            return
        finally:
            del self.server.waiting[self]
        journal.add(owner, exchange)
        if not self.relayed:
            self._answer(self.server.change(exchange) if self.server.change else exchange.response)

    def _request(self) -> HttpRequest:
        """Read the request in the form the API should get it.

        Returns:
            The request.
        """
        # Reading a chunked body adds its length to the headers, so the body goes first.
        body = self._body()

        # The standard library cannot open these two, and an unread body shows no fields.
        if coding := self.headers.get("Accept-Encoding"):
            self.headers.replace_header("Accept-Encoding", re.sub(r"\b(br|zstd)\b", "identity", coding))

        # A client that sees the proxy as an HTTP proxy sends a full URL. Some clients send raw UTF-8 in it.
        target = quote(re.sub(r"^https?://[^/]*", "", self.path).encode("latin-1"), safe=string.punctuation)
        return HttpRequest(self.command, target, headers=self._passed_on(self.headers.items()), body=body)

    def _relay_events(self, head: HttpResponse, answer: http.client.HTTPResponse) -> HttpResponse:
        """Pass events on as they come, because a stream may never end. It is over when either side leaves.

        Returns:
            The answer with the events that came through.
        """
        self.relayed = self.close_connection = True
        self._send_head(head, {"Connection": "close"})
        events = b""
        with suppress(OSError, http.client.HTTPException):
            while part := answer.read1(65536):
                events += part
                self.wfile.write(part)
        return replace(head, body=events)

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
        # The answer to HEAD names a length without a body, so that header has to stay as it is.
        if self.command == "HEAD" or response.status in (204, 304):
            self._send_head(response, {})
        else:
            self._send_head(response, {"Content-Length": str(len(response.body))})
            self.wfile.write(response.body)

    def _send_head(self, response: HttpResponse, own: dict[str, str]) -> None:
        self.send_response_only(response.status, response.reason)
        kept = [(name, value) for name, value in self._passed_on(response.headers) if name.title() not in own]
        for name, value in [*kept, *own.items()]:
            self.send_header(name, value)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        """Print nothing, the journal has it all."""
