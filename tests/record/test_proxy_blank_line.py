import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lesstests.record.proxy import Address, RecordingProxy


class _Api(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response_only(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_an_empty_line_before_a_request_is_ignored() -> None:
    """Requirement: RFC 9112 section 2.2. Some clients send an extra line end after a body."""
    call = b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 3\r\n"
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as api:
        thread = threading.Thread(target=api.serve_forever, args=(0.02,))
        thread.start()
        try:
            with (
                RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.server_port)) as proxy,
                socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
            ):
                client.sendall(b"\r\n\r\n" + call + b"\r\none\r\n" + call + b"Connection: close\r\n\r\ntwo")
                with client.makefile("rb") as stream:
                    answers = stream.read()
                exchanges, errors = proxy.log.take()
        finally:
            api.shutdown()
            thread.join()
    assert answers.count(b"HTTP/1.1 200 OK") == 2
    assert [entry.request.body.data for entry in exchanges] == [b"one", b"two"]
    assert not errors
