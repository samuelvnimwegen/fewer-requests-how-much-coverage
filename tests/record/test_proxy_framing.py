import socket
import threading
from collections.abc import Iterator

import pytest

from lesstests.record.proxy import Address, RecordingProxy

CHUNKED = b"Transfer-Encoding: chunked"


@pytest.fixture
def api() -> Iterator[Address]:
    """An API that sends each request back as the answer body, with its framing."""
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve() -> None:
            while True:
                try:
                    client, _ = server.accept()
                except OSError:
                    return
                with client:
                    client.settimeout(0.2)
                    data = b""
                    try:
                        while part := client.recv(65536):
                            data += part
                    except TimeoutError:
                        pass
                    client.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(data) + data)

        threading.Thread(target=serve, daemon=True).start()
        yield Address("127.0.0.1", server.getsockname()[1])
        server.shutdown(socket.SHUT_RDWR)


def _ask(port: int, method: bytes, lines: list[bytes], body: bytes) -> bytes:
    head = b"\r\n".join([method + b" / HTTP/1.1", b"Host: x", b"Connection: close", *lines])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(head + b"\r\n\r\n" + body)
        with client.makefile("rb") as stream:
            return stream.read()


@pytest.mark.parametrize(
    ("method", "lines", "body", "framing", "sent"),
    [
        (b"POST", [], b"", None, b""),
        (b"PUT", [b"Content-Length: 0"], b"", b"Content-Length: 0", b""),
        (b"DELETE", [b"Content-Length: 0"], b"", b"Content-Length: 0", b""),
        (b"GET", [], b"", None, b""),
        (b"POST", [b"Content-Length: 3"], b"abc", b"Content-Length: 3", b"abc"),
        (b"POST", [b"Content-Length: 3, 3"], b"abc", b"Content-Length: 3", b"abc"),
        (b"POST", [CHUNKED], b"1\r\na\r\n2\r\nbc\r\n0\r\n\r\n", CHUNKED, b"3\r\nabc\r\n0\r\n\r\n"),
        (b"POST", [CHUNKED], b"0\r\n\r\n", CHUNKED, b"0\r\n\r\n"),
        (b"POST", [CHUNKED, b"Content-Length: 9"], b"1\r\na\r\n0\r\n\r\n", CHUNKED, b"1\r\na\r\n0\r\n\r\n"),
    ],
)
def test_the_api_sees_how_the_test_framed_its_body(
    api: Address, method: bytes, lines: list[bytes], body: bytes, framing: bytes | None, sent: bytes
) -> None:
    """Requirement: An API that needs a length or refuses chunks answers the same through the proxy."""
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        answer = _ask(proxy.port, method, lines, body)
        _, errors = proxy.log.take()
    head, _, got = answer.partition(b"\r\n\r\n")[2].partition(b"\r\n\r\n")
    seen = [line for line in head.split(b"\r\n") if line.lower().startswith((b"content-length", b"transfer-encoding"))]
    assert seen == ([framing] if framing else [])
    assert got == sent
    assert not errors


@pytest.mark.parametrize("value", [b"3\r\nContent-Length: 5", b"3, 5", b"3,", b"+3", b""])
def test_unclear_lengths_are_refused(api: Address, value: bytes) -> None:
    """Requirement: RFC 9112 section 6.3. The rest of the body must never turn into a request."""
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        answer = _ask(proxy.port, b"POST", [b"Content-Length: " + value], b"abcde")
        exchanges, errors = proxy.log.take()
    assert answer.startswith(b"HTTP/1.1 400")
    assert not exchanges
    assert len(errors) == 1
