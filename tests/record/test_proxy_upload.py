import contextlib
import socket
import struct
import threading
import time
from collections.abc import Callable, Generator

from lesstests.record.proxy import Address, ExchangeLog, RecordingProxy

Api = Callable[[socket.socket], None]


@contextlib.contextmanager
def _proxy(api: Api) -> Generator[tuple[socket.socket, ExchangeLog]]:
    """One client connection to a proxy whose API handles one connection."""
    failures: list[BaseException] = []

    def serve() -> None:
        connection, _ = server.accept()
        connection.settimeout(5)
        with connection:
            try:
                api(connection)
            except BaseException as error:
                failures.append(error)

    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=serve)
        thread.start()
        upstream = Address("127.0.0.1", server.getsockname()[1])
        with (
            RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy,
            socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
        ):
            yield client, proxy.log
        thread.join(10)
    assert not failures


def _until(connection: socket.socket, end: bytes) -> bytes:
    data = b""
    while end not in data:
        part = connection.recv(65536)
        assert part, data
        data += part
    return data


def _rows(log: ExchangeLog, count: int = 1) -> list[tuple[int, bytes]]:
    stop = time.monotonic() + 5
    found: list[tuple[int, bytes]] = []
    while len(found) < count and time.monotonic() < stop:
        exchanges, errors = log.take()
        assert not errors
        found += [(entry.response.status, entry.request.body.data) for entry in exchanges]
        time.sleep(0.01)
    return found


def _head(*lines: bytes) -> bytes:
    return b"POST /files HTTP/1.1\r\nHost: x\r\n" + b"".join(lines) + b"\r\n"


def _answer(status: bytes) -> bytes:
    return b"HTTP/1.1 " + status + b"\r\nContent-Length: 2\r\n\r\nno"


def test_an_early_refusal_of_a_large_upload_reaches_the_test() -> None:
    """Requirement: An API that answers 413 and hangs up is not a broken API."""

    def api(connection: socket.socket) -> None:
        _until(connection, b"\r\n\r\n")
        connection.sendall(_answer(b"413 Content Too Large"))
        time.sleep(0.05)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    with _proxy(api) as (client, log):
        body = b"x" * 5_000_000
        client.sendall(_head(b"Content-Length: %d\r\n" % len(body)))
        client.sendall(body)
        assert _until(client, b"no").startswith(b"HTTP/1.1 413")
        [(status, _)] = _rows(log)
    assert status == 413
