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
