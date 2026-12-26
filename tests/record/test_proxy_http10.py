import socket
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lesstests.record.proxy import Address, LoopbackProxy, RecordingProxy


class _Api(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    release = threading.Event()

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/events":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\none\r\n")
            self.release.wait(3)
            self.wfile.write(b"3\r\ntwo\r\n0\r\n\r\n")
            return
        if self.path == "/hints":
            self.wfile.write(b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\n")
        body = (self.headers["Host"] or "no host").encode()
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(body) + body)


@pytest.fixture
def api() -> Iterator[Address]:
    _Api.release.clear()
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        yield Address("127.0.0.1", server.server_port)
        server.shutdown()
        thread.join()


def _ask(port: int, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(data)
        with client.makefile("rb") as stream:
            return stream.read()


def test_an_old_request_without_host_gets_the_address_it_called(api: Address) -> None:
    """Requirement: HTTP/1.1 needs Host, so an API may refuse the request the proxy sends without it."""
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        assert _ask(proxy.port, b"GET / HTTP/1.0\r\n\r\n").endswith(b"\r\n\r\n127.0.0.1:%d" % proxy.port)
        assert _ask(proxy.port, b"GET / HTTP/1.1\r\nConnection: close\r\n\r\n").endswith(b"no host")


def test_an_old_request_for_a_full_address_gets_that_host(api: Address) -> None:
    with LoopbackProxy(Address("127.0.0.1", 0)) as proxy:
        answer = _ask(proxy.port, b"GET http://localhost:%d/ HTTP/1.0\r\n\r\n" % api.port)
        assert answer.endswith(b"\r\n\r\nlocalhost:%d" % api.port)


def test_an_old_client_gets_no_interim_answer(api: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        assert _ask(proxy.port, b"GET /hints HTTP/1.0\r\nHost: x\r\n\r\n").startswith(b"HTTP/1.1 200 OK")


def test_an_old_client_that_keeps_its_connection_is_told_so(api: Address) -> None:
    call = b"GET / HTTP/1.0\r\nHost: x\r\n"
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        answer = _ask(proxy.port, call + b"Connection: keep-alive\r\n\r\n" + call + b"\r\n")
    assert answer.count(b"HTTP/1.1 200 OK") == 2
    assert answer.lower().count(b"connection: keep-alive") == 1


def test_an_old_client_gets_events_as_they_come_and_without_chunks(api: Address) -> None:
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(b"GET /events HTTP/1.0\r\nHost: x\r\nConnection: keep-alive\r\n\r\n")
        got = b""
        started = time.monotonic()
        while b"one" not in got:
            got += client.recv(4096)
        assert time.monotonic() - started < 2
        _Api.release.set()
        with client.makefile("rb") as stream:
            got += stream.read()
        exchanges, errors = proxy.log.take()
    assert got.endswith(b"\r\n\r\nonetwo")
    assert b"chunked" not in got
    assert b"keep-alive" not in got
    assert not errors
    assert exchanges[0].response.body.data == b"onetwo"
