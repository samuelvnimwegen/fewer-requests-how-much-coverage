import contextlib
import gzip
import socket
import socketserver
import time
import tracemalloc
from collections.abc import Generator, Iterator
from io import BytesIO

import pytest

from lesstests.api_traffic.request_response import Body, Headers, HttpResponse
from lesstests.record.connection import _Answer
from lesstests.record.forwarding import _ForwardingHandler
from lesstests.record.proxy import Address, RecordingProxy
from lesstests.record.tls import CertificateAuthority
from lesstests.record.upstream import HttpsUpstream

LOCAL = Address("127.0.0.1", 0)
REQUEST = b"GET /report HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
CHUNKED, OPEN = b"Transfer-Encoding: chunked\r\n\r\n", b"\r\n"
EVENTS = b"Content-Type: text/event-stream\r\n"
ZIPPED = gzip.compress(b'{"ok": true}', mtime=0)


class _Api:
    """An API that sends exactly the bytes a test gives it, over HTTP or HTTPS."""

    def __init__(self, tls: CertificateAuthority | None = None) -> None:
        self._server = socket.create_server((LOCAL.host, 0))
        self._context = tls.server_context("localhost") if tls else None
        port = self._server.getsockname()[1]
        self.address = HttpsUpstream(f"https://localhost:{port}", tls.ca_pem) if tls else Address(LOCAL.host, port)

    @contextlib.contextmanager
    def request(self) -> Generator[socket.socket]:
        """Accept one connection and read its request.

        Yields:
            The connection to answer on.
        """
        service, _ = self._server.accept()
        if self._context:
            service = self._context.wrap_socket(service, server_side=True)
        with service:
            service.recv(4096)
            yield service

    def close(self) -> None:
        self._server.close()


@pytest.fixture(scope="module")
def authority(tmp_path_factory: pytest.TempPathFactory) -> CertificateAuthority:
    return CertificateAuthority.load_or_create(tmp_path_factory.mktemp("tls") / "ca")


@pytest.fixture(params=["http", "https"])
def api(request: pytest.FixtureRequest, authority: CertificateAuthority) -> Iterator[_Api]:
    server = _Api(authority if request.param == "https" else None)
    yield server
    server.close()


@pytest.fixture
def slow_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pause after every write of the proxy, so a client sees what one write held."""
    write = socketserver._SocketWriter.write  # pyright: ignore[reportAttributeAccessIssue]

    def pause(self: object, data: bytes) -> int:
        size = write(self, data)
        time.sleep(0.1)
        return size

    monkeypatch.setattr(socketserver._SocketWriter, "write", pause)  # pyright: ignore[reportAttributeAccessIssue]


@pytest.mark.usefixtures("slow_writes")
@pytest.mark.parametrize(
    ("start", "end"),
    [
        (CHUNKED + b"5\r\nfirst\r\n", b"0\r\n\r\n"),
        (EVENTS + CHUNKED + b"5;a=b\r\nfirst\r\n", b"0\r\n\r\n"),
        (OPEN + b"first", b""),
        (EVENTS + b"Content-Length: 8\r\n\r\nfirst", b"end"),
        (EVENTS + b"Content-Length: 5\r\n\r\nfirst", b""),
        (b"Content-Length: 8\r\n\r\nfirst", b"end"),
        (b"Content-Length: 5\r\n\r\nfirst", b""),
    ],
)
def test_the_headers_and_a_part_that_is_already_there_arrive_together(api: _Api, start: bytes, end: bytes) -> None:
    """Requirement: A test that acts right after the headers finds the first part, as without a proxy."""
    with (
        RecordingProxy(LOCAL, api.address) as proxy,
        socket.create_connection((LOCAL.host, proxy.port), timeout=5) as client,
    ):
        client.sendall(REQUEST)
        with api.request() as service:
            service.sendall(b"HTTP/1.1 200 OK\r\n" + start)
            headers, _, body = client.recv(65536).partition(b"\r\n\r\n")
            service.sendall(end)
        assert headers.startswith(b"HTTP/1.1 200 OK\r\n")
        assert b"first" in body
        while client.recv(65536):
            pass
        exchanges, errors = proxy.log.take()
    assert not errors
    assert exchanges[0].response.body.data == b"first" + (b"end" if end == b"end" else b"")


@pytest.mark.parametrize(
    ("start", "rest"),
    [
        (CHUNKED, b"5\r\nfirst\r\n0\r\n\r\n"),
        (CHUNKED + b"5", b"\r\nfirst\r\n0\r\n\r\n"),
        (CHUNKED + b"5\r\n", b"first\r\n0\r\n\r\n"),
        (CHUNKED + b"0\r\n", b"\r\n"),
        (CHUNKED + b"0\r\nX-A: 1\r\n", b"\r\n"),
        (EVENTS + CHUNKED, b"5\r\nfirst\r\n0\r\n\r\n"),
        (EVENTS + b"Content-Length: 5\r\n\r\n", b"first"),
        (EVENTS + OPEN, b"first"),
        (OPEN, b"first"),
        (b"Content-Length: 5\r\n\r\n", b"first"),
    ],
)
def test_the_headers_never_wait_for_a_first_part(api: _Api, start: bytes, rest: bytes) -> None:
    """Requirement: The API here sends no more until the client has the headers, so any wait ends in a time limit."""
    with (
        RecordingProxy(LOCAL, api.address) as proxy,
        socket.create_connection((LOCAL.host, proxy.port), timeout=5) as client,
    ):
        client.sendall(REQUEST)
        with api.request() as service:
            service.sendall(b"HTTP/1.1 200 OK\r\n" + start)
            assert client.recv(65536).endswith(b"\r\n\r\n")
            service.sendall(rest)
        while client.recv(65536):
            pass
        exchanges, errors = proxy.log.take()
    assert not errors
    assert exchanges[0].response.body.data == (b"first" if b"first" in rest else b"")


@pytest.mark.parametrize(
    ("method", "answer", "body", "sent"),
    [
        (b"GET", b"200 OK\r\n" + CHUNKED + b"3\r\none\r\n3\r\ntwo\r\n0\r\n\r\n", b"onetwo", None),
        (b"GET", b"200 OK\r\nContent-Length: 6\r\n\r\nonetwo", b"onetwo", b"onetwo"),
        (b"GET", b"200 OK\r\n\r\nonetwo", b"onetwo", b"onetwo"),
        (b"GET", b"200 OK\r\nContent-Length: 0\r\n\r\n", b"", b""),
        (b"GET", b"200 OK\r\n" + EVENTS + b"Content-Length: 0\r\n\r\n", b"", b""),
        (b"GET", b"200 OK\r\n" + CHUNKED + b"0\r\n\r\n", b"", None),
        (b"HEAD", b"200 OK\r\nContent-Length: 6\r\n\r\n", b"", b""),
        (b"HEAD", b"200 OK\r\n" + CHUNKED, b"", b""),
        (b"GET", b"204 No Content\r\n\r\n", b"", b""),
        (b"GET", b'304 Not Modified\r\nETag: "a"\r\nContent-Length: 6\r\n\r\n', b"", b""),
        (
            b"GET",
            b"200 OK\r\nContent-Encoding: gzip\r\nContent-Length: %d\r\n\r\n%s" % (len(ZIPPED), ZIPPED),
            ZIPPED,
            ZIPPED,
        ),
        (
            b"GET",
            b"200 OK\r\nTrailer: X-A\r\n" + CHUNKED + b"3\r\none\r\n0\r\nX-A: 1\r\n\r\n",
            b"one",
            b"3\r\none\r\n0\r\nX-A: 1\r\n\r\n",
        ),
    ],
)
def test_the_recording_and_the_body_stay_the_same(
    api: _Api, method: bytes, answer: bytes, body: bytes, sent: bytes | None
) -> None:
    with (
        RecordingProxy(LOCAL, api.address) as proxy,
        socket.create_connection((LOCAL.host, proxy.port), timeout=5) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(REQUEST.replace(b"GET", method))
        with api.request() as service:
            service.sendall(b"HTTP/1.1 " + answer)
        headers, _, got = stream.read().partition(b"\r\n\r\n")
        exchanges, errors = proxy.log.take()
    status, _, rest = answer.partition(b"\r\n")
    assert not errors
    assert headers.startswith(b"HTTP/1.1 " + status)
    assert got == (rest.partition(CHUNKED)[2] if sent is None else sent)
    assert len(exchanges) == 1
    assert exchanges[0].response.body.data == body
    lines = (b"\r\n" + rest).partition(b"\r\n\r\n")[0].decode().split("\r\n")[1:]
    assert exchanges[0].response.headers.pairs == tuple(tuple(line.split(": ", 1)) for line in lines)


@pytest.mark.parametrize(
    "start", [CHUNKED + b"5\r\nfirst\r\n", EVENTS + b"Content-Length: 8\r\n\r\nfirst", CHUNKED + b"zz\r\nfirst\r\n"]
)
def test_an_answer_that_breaks_off_still_sends_its_headers_and_no_row(api: _Api, start: bytes) -> None:
    with (
        RecordingProxy(LOCAL, api.address) as proxy,
        socket.create_connection((LOCAL.host, proxy.port), timeout=5) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(REQUEST)
        with api.request() as service:
            service.sendall(b"HTTP/1.1 200 OK\r\n" + start)
        headers, end, body = stream.read().partition(b"\r\n\r\n")
        exchanges, errors = proxy.log.take()
    assert headers.startswith(b"HTTP/1.1 200 OK\r\n")
    assert end
    assert (b"first" in body) == (b"zz" not in start)
    assert not body.endswith(b"0\r\n\r\n")
    assert not exchanges
    assert len(errors) == 1


def test_a_large_body_is_not_copied_again() -> None:
    class Client(BytesIO):
        size = 0

        def write(self, data: bytes | memoryview, /) -> int:  # pyright: ignore[reportIncompatibleMethodOverride]
            self.size += len(data)
            return len(data)

    handler = _ForwardingHandler.__new__(_ForwardingHandler)
    handler.wfile = client = Client()
    handler.command, handler.request_version, handler.close_connection = "GET", "HTTP/1.1", False
    handler._upload = None
    response = HttpResponse(200, "OK", Headers(), Body(b"x" * 50_000_000))
    tracemalloc.start()
    try:
        handler._send_response(response, None)
        assert tracemalloc.get_traced_memory()[1] < 1_000_000
    finally:
        tracemalloc.stop()
    assert client.size > 50_000_000


def test_a_look_at_the_answer_keeps_away_from_an_unfinished_upload() -> None:
    """Requirement: The upload writes in another thread, where a changed time limit would end it."""
    service, upstream = socket.socketpair()
    with service, upstream:
        service.sendall(b"HTTP/1.1 200 OK\r\n\r\nfirst")
        with _Answer(bytearray(), None, upstream, asked=False) as answer:
            answer.begin()
            handler = _ForwardingHandler.__new__(_ForwardingHandler)
            handler._upload = object()  # pyright: ignore[reportAttributeAccessIssue]
            assert not handler._starts(answer, upstream)
            handler._upload = None
            assert handler._starts(answer, upstream)
