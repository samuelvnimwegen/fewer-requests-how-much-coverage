import socket
from pathlib import Path

import pytest

from lesstests.record.proxy import Address, RecordingProxy
from lesstests.suite.plugin.lesstests_marks import LogStatus
from lesstests.suite.watch import EXCHANGES, Watch

HOST = b" HTTP/1.1\r\nHost: x\r\n"
REFUSED = [
    (b"GET /?" + b"a" * 70_000 + HOST, 414),
    (b"GET /long" + HOST + b"X-Long: " + b"a" * 70_000 + b"\r\n", 431),
    (b"GET /many" + HOST + b"X-A: 1\r\n" * 150, 431),
    (b"GET /a b" + HOST, 400),
    (b"POST /space" + HOST + b"X-A : 1\r\nX-B: 2\r\nContent-Length: 3\r\n", 400),
    (b"POST /no-colon" + HOST + b"broken\r\nContent-Length: 3\r\n", 400),
    (b"G\x01T /token" + HOST, 501),
    (b"POST /fold HTTP/1.1\r\n Host: x\r\n", 400),
]


def _ask(port: int, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(data)
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as stream:
            return stream.readline()


@pytest.mark.parametrize(("head", "status"), REFUSED)
def test_a_request_the_proxy_cannot_read_leaves_one_error(refused_port: int, head: bytes, status: int) -> None:
    """Requirement: No request is refused without a trace, and no header is dropped in silence."""
    with RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", refused_port)) as proxy:
        assert _ask(proxy.port, head + b"\r\n").startswith(f"HTTP/1.1 {status}".encode())
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert len(errors) == 1
    assert "refused" in errors[0]
    assert len(errors[0]) < 400


def test_a_refused_request_is_counted_in_the_watch_log(refused_port: int, tmp_path: Path) -> None:
    with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", refused_port), tmp_path) as watch:
        _ask(watch.port, REFUSED[2][0] + b"\r\n")
    rows = list(LogStatus.rows(tmp_path / EXCHANGES))
    assert len(rows) == 1
    assert rows[0]["error"].startswith("The proxy refused GET /many")
    assert rows[0]["sent_ns"] <= rows[0]["ns"]


def test_an_answer_with_a_broken_header_line_is_an_error() -> None:
    """Requirement: The headers after a broken line do not vanish from an answer."""
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(b"GET /" + HOST + b"\r\n")
        service, _ = api.accept()
        with service:
            service.recv(4096)
            service.sendall(b"HTTP/1.1 200 OK\r\nBad Name: 1\r\nX-B: 2\r\nContent-Length: 2\r\n\r\nok")
            assert client.recv(4096).startswith(b"HTTP/1.1 502")
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert "broken header line" in errors[0]


def test_a_multipart_request_without_a_body_is_no_broken_header(refused_port: int) -> None:
    head = b"POST /form" + HOST + b"Content-Type: multipart/form-data; boundary=b\r\nConnection: close\r\n\r\n"
    with RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", refused_port)) as proxy:
        assert _ask(proxy.port, head).startswith(b"HTTP/1.1 502")
