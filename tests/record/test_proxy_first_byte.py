import socket
import time

import pytest

from lesstests.record.proxy import Address, RecordingProxy


@pytest.mark.parametrize("start", [b"", b"o"])
def test_the_headers_do_not_wait_for_the_body(start: bytes) -> None:
    """Requirement: A test with a time limit per read sees the headers as soon as the API sends them."""
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=2) as client,
    ):
        client.sendall(b"GET /report HTTP/1.1\r\nHost: x\r\n\r\n")
        service, _ = api.accept()
        with service:
            service.recv(4096)
            service.sendall(b"HTTP/1.1 200 OK\r\nX-A: 1\r\nContent-Length: 2\r\n\r\n" + start)
            got = b""
            while b"\r\n\r\n" not in got:
                got += client.recv(4096)
            assert b"Content-Length: 2\r\n" in got
            service.sendall(b"ok"[len(start) :])
            while not got.endswith(b"\r\n\r\nok"):
                got += client.recv(4096)
        exchanges, errors = proxy.log.take()
    assert not errors
    assert exchanges[0].response.body.data == b"ok"


def test_an_answer_that_ends_right_after_its_headers_is_a_502() -> None:
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=2) as client,
    ):
        client.sendall(b"GET /report HTTP/1.1\r\nHost: x\r\n\r\n")
        service, _ = api.accept()
        with service:
            service.recv(4096)
            service.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n")
        assert client.recv(4096).startswith(b"HTTP/1.1 502")
        time.sleep(0.05)
        assert len(proxy.log.take()[1]) == 1
