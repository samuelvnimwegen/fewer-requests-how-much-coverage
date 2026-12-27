import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lesstests.record.proxy import Address, RecordingProxy


class _Api(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/new":
            head = b"HTTP/1.1 426 Upgrade Required\r\nUpgrade: TLS/1.2\r\nConnection: Upgrade\r\n"
            self.wfile.write(head + b"Content-Length: 2\r\n\r\nno")
            return
        names = ("te", "upgrade", "http2-settings", "x-other")
        seen = ",".join(name for name in names if name in self.headers).encode()
        trailer = b"X-Sum: 9\r\n" if "trailers" in self.headers.get("TE", "") else b""
        head = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nUpgrade: h2c\r\n\r\n"
        self.wfile.write(head + b"%x\r\n%s\r\n0\r\n%s\r\n" % (len(seen), seen, trailer))


@pytest.fixture
def port() -> Iterator[int]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        with RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", server.server_port)) as proxy:
            yield proxy.port
        server.shutdown()
        thread.join()


def _ask(port: int, target: str, *lines: str) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall("\r\n".join([f"GET {target} HTTP/1.1", "Host: x", *lines, "", ""]).encode())
        with client.makefile("rb") as stream:
            return stream.read()


def test_a_client_that_accepts_trailers_gets_them(port: int) -> None:
    """Requirement: An API may send trailers only to a client that asks for them (RFC 9110, 10.1.4)."""
    answer = _ask(port, "/", "TE: gzip;q=0.5, Trailers", "Connection: close, TE")
    assert answer.endswith(b"te\r\n0\r\nX-Sum: 9\r\n\r\n")
    assert _ask(port, "/", "TE: gzip", "Connection: close, TE").endswith(b"\r\n0\r\n\r\n")


def test_an_upgrade_offer_stays_out_but_a_required_upgrade_is_named(port: int) -> None:
    """Requirement: A 426 has to say which protocol the API wants (RFC 9110, 15.5.22)."""
    answer = _ask(port, "/new", "Connection: close")
    assert answer.startswith(b"HTTP/1.1 426 Upgrade Required\r\n")
    assert b"\r\nUpgrade: TLS/1.2\r\n" in answer
    offer = ["Upgrade: h2c", "HTTP2-Settings: AAMA", "X-Other: 1", "Connection: close, Upgrade, HTTP2-Settings"]
    answer = _ask(port, "/", *offer)
    assert b"x-other\r\n0\r\n" in answer
    assert b"http2-settings" not in answer
    assert b"Upgrade" not in answer
