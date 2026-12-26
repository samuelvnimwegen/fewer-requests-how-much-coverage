import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lesstests.record.proxy import Address, RecordingProxy


class _Api(BaseHTTPRequestHandler):
    replies = {
        "/hints": (
            b"HTTP/1.1 102 Processing\r\n\r\nHTTP/1.1 103 Early Hints\r\nLink: </css>\r\n\r\n"
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        ),
        "/empty": b"HTTP/1.1 204 No Content\r\n\r\n",
        "/cached": b"HTTP/1.1 304 Not Modified\r\nContent-Length: 123\r\n\r\n",
        "/unknown-size": b"HTTP/1.1 304 Not Modified\r\n\r\n",
    }

    def do_GET(self) -> None:  # noqa: N802
        self.wfile.write(self.replies[self.path])


@pytest.fixture
def api() -> Iterator[Address]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield Address("127.0.0.1", server.server_port)
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    ("path", "status"), [("/hints", 200), ("/empty", 204), ("/cached", 304), ("/unknown-size", 304)]
)
def test_proxy_keeps_response_headers_and_logs_only_the_final_answer(api: Address, path: str, status: int) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
            client.sendall(f"GET {path} HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n".encode())
            with client.makefile("rb") as stream:
                assert stream.read() == _Api.replies[path]
        exchanges, errors = proxy.log.take()
    assert not errors
    assert [entry.response.status for entry in exchanges] == [status]


@pytest.mark.parametrize(("count", "expected"), [(99, 200), (100, 200), (101, 502)])
def test_interim_limit_does_not_count_the_final_reply(
    api: Address, count: int, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    hints = b"HTTP/1.1 103 Early Hints\r\n\r\n" * count
    monkeypatch.setitem(_Api.replies, "/many", hints + b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
            client.sendall(b"GET /many HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            with client.makefile("rb") as stream:
                reply = stream.read()
        exchanges, errors = proxy.log.take()
    assert f"HTTP/1.1 {expected} ".encode() in reply
    assert len(exchanges) == (expected == 200)
    assert len(errors) == (expected == 502)
