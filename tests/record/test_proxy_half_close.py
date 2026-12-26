import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lesstests.record.proxy import Address, RecordingProxy

PARTS = 6


class _Api(BaseHTTPRequestHandler):
    ended = threading.Event()

    def do_GET(self) -> None:  # noqa: N802
        self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        try:
            for _ in range(PARTS if self.path == "/slow" else 1000):
                time.sleep(0.3)
                self.wfile.write(b"3\r\none\r\n")
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            self.ended.set()


@pytest.mark.parametrize("path", ["/slow", "/endless"])
def test_a_client_that_only_stops_sending_gets_the_whole_answer(path: str) -> None:
    """Requirement: Closing the sending side after a request does not mean that the client left."""
    _Api.ended.clear()
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as api:
        thread = threading.Thread(target=api.serve_forever, args=(0.02,))
        thread.start()
        try:
            with RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.server_port)) as proxy:
                with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client:
                    client.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
                    client.shutdown(socket.SHUT_WR)
                    with client.makefile("rb") as stream:
                        got = stream.read() if path == "/slow" else stream.read(100)
                if path == "/endless":
                    assert _Api.ended.wait(4), "The stream must still end once the client is really gone"
                time.sleep(0.1)
                exchanges, _ = proxy.log.take()
        finally:
            api.shutdown()
            thread.join()
    assert path == "/endless" or got.endswith(b"0\r\n\r\n")
    assert len(exchanges) == 1
    if path == "/slow":
        assert exchanges[0].response.body.data == b"one" * PARTS


@pytest.mark.parametrize("leaves", [False, True])
@pytest.mark.parametrize(
    ("head", "first", "last"),
    [
        (b"Content-Length: 6", b"one", b"two"),
        (b"Transfer-Encoding: chunked", b"3\r\none\r\n", b"3\r\ntwo\r\n0\r\n\r\n"),
    ],
)
def test_a_client_that_stops_sending_halfway_gets_the_last_bytes(
    head: bytes, first: bytes, last: bytes, leaves: bool
) -> None:
    """Requirement: Only the client's sending side ended, so the rest of the answer is still for it."""
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(b"GET /report HTTP/1.1\r\nHost: x\r\n\r\n")
        service, _ = api.accept()
        with service:
            service.recv(4096)
            service.sendall(b"HTTP/1.1 200 OK\r\n" + head + b"\r\n\r\n" + first)
            got = b""
            while not got.endswith(first):
                got += client.recv(4096)
            if leaves:
                client.close()
            else:
                client.shutdown(socket.SHUT_WR)

            # The proxy looks for a silent client 20 times per second and gives up after one second.
            time.sleep(0.3)
            service.sendall(last)
            while not leaves and (part := client.recv(4096)):
                got += part
            exchanges, errors = proxy.log.take()
            limit = time.monotonic() + 5
            while not exchanges and time.monotonic() < limit:
                time.sleep(0.05)
                exchanges, errors = proxy.log.take()
    assert leaves or got.endswith(first + last)
    assert [exchange.response.body.data for exchange in exchanges] == [b"onetwo"]
    assert not errors
