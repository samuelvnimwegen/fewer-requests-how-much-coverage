import socket
import threading
from collections.abc import Iterator

import pytest

from lesstests.record.proxy import Address, RecordingProxy


@pytest.fixture
def api() -> Iterator[Address]:
    """An API that sends each request back as the answer body."""
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve() -> None:
            while True:
                try:
                    client, _ = server.accept()
                except OSError:
                    return
                with client:
                    data = client.recv(65536)
                    client.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(data) + data)

        threading.Thread(target=serve, daemon=True).start()
        yield Address("127.0.0.1", server.getsockname()[1])
        server.shutdown(socket.SHUT_RDWR)


def _ask(port: int, line: bytes, rest: bytes = b"") -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(line + b" HTTP/1.1\r\nHost: x\r\nConnection: close\r\n" + rest + b"\r\n")
        with client.makefile("rb") as stream:
            return stream.read()


@pytest.mark.parametrize("method", ["LIST", "PROPFIND", "QUERY", "PURGE", "TRACE", "M-SEARCH", "get"])
def test_every_method_reaches_the_api_and_the_recording(api: Address, method: str) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        answer = _ask(proxy.port, f"{method} /pets".encode())
        exchanges, errors = proxy.log.take()
    assert answer.startswith(b"HTTP/1.1 200 OK")
    assert f"\r\n\r\n{method} /pets HTTP/1.1\r\n".encode() in answer
    assert [entry.request.method for entry in exchanges] == [method]
    assert not errors


def test_a_method_that_is_no_token_is_refused(api: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        assert _ask(proxy.port, b"GE\x01T /pets").startswith(b"HTTP/1.1 501")


@pytest.mark.parametrize(
    ("target", "sent"), [(b"http://local", b"*"), (b"*", b"*"), (b"http://local/", b"/"), (b"http://local?a", b"/?a")]
)
def test_options_for_the_whole_server_keeps_its_star(api: Address, target: bytes, sent: bytes) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        assert b"\r\n\r\nOPTIONS " + sent + b" HTTP/1.1\r\n" in _ask(proxy.port, b"OPTIONS " + target)
        assert proxy.log.take()[0][0].request.target == sent.decode()
