"""A client that ends its connection must hear that the proxy closes it, or it sends its next request there."""

import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lesstests.record.proxy import Address, RecordingProxy


class _Api(BaseHTTPRequestHandler):
    """Never names the connection itself, so every such header comes from the proxy."""

    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        heads = {
            "/length": b"200 OK\r\nContent-Length: 2\r\n\r\nok",
            "/empty": b"204 No Content\r\n\r\n",
            "/chunked": b"200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\r\n0\r\n\r\n",
            "/open": b"200 OK\r\n\r\nok",
            "/upgrade": b"426 Upgrade Required\r\nUpgrade: h2c\r\nConnection: Upgrade\r\nContent-Length: 2\r\n\r\nno",
        }
        self.wfile.write(b"HTTP/1.1 " + heads[self.path])
        self.close_connection = self.path == "/open"

    def do_HEAD(self) -> None:  # noqa: N802
        events = b"Content-Type: text/event-stream\r\nTransfer-Encoding: chunked"
        head = events if self.path == "/events" else b"Content-Length: 2"
        self.wfile.write(b"HTTP/1.1 200 OK\r\n" + head + b"\r\n\r\n")


@pytest.fixture
def port() -> Iterator[int]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        with RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", server.server_port)) as proxy:
            yield proxy.port
        server.shutdown()
        thread.join()


def _options(head: bytes) -> list[str]:
    lines = head.decode().lower().split("\r\n")
    return [value.strip() for line in lines if line.startswith("connection:") for value in line[11:].split(",")]


@pytest.mark.parametrize("asked", ["close", "TE, Close"])
@pytest.mark.parametrize(
    ("method", "target"),
    [
        ("GET", "/length"),
        ("GET", "/empty"),
        ("GET", "/chunked"),
        ("GET", "/open"),
        ("GET", "/upgrade"),
        ("HEAD", "/length"),
        ("HEAD", "/events"),
    ],
)
def test_the_answer_says_that_the_connection_ends(port: int, method: str, target: str, asked: str) -> None:
    """Requirement: A server that gets the close option should send it back in its last answer (RFC 9112, 9.6)."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(f"{method} {target} HTTP/1.1\r\nHost: x\r\nConnection: {asked}\r\n\r\n".encode())
        with client.makefile("rb") as stream:
            head, _, body = stream.read().partition(b"\r\n\r\n")
    assert _options(head).count("close") == 1
    assert method == "GET" or not body


def test_a_connection_that_stays_open_does_not_say_close(port: int) -> None:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        for _ in range(2):
            client.sendall(b"GET /length HTTP/1.1\r\nHost: x\r\n\r\n")
            answer = b""
            while not answer.endswith(b"ok"):
                answer += client.recv(4096)
            assert not _options(answer.partition(b"\r\n\r\n")[0])
