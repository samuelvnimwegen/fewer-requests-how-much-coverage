"""An API must hear at once that its client left, also while it sends its answer."""

import socket
import threading
import time
from collections.abc import Callable

import pytest

from lesstests.api_traffic.request_response import Exchange
from lesstests.record.proxy import Address, RecordingProxy

ENDS = {
    "chunked": b"Transfer-Encoding: chunked\r\n\r\n4\r\npart\r\n",
    "events": b"Content-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n4\r\npart\r\n",
    "length": b"Content-Length: 8\r\n\r\npart",
    "open": b"Connection: close\r\n\r\npart",
}


class Api:
    """Send half an answer and keep the time until the client ends."""

    def __init__(self, kind: str, rest: bytes = b"") -> None:
        """Send the rest after a moment, or hang up as soon as the client ends."""
        self.kind = kind
        self.rest = rest
        self.heard: float | None = None
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self._serve)
        self.thread.start()

    def _serve(self) -> None:
        connection, _ = self.listener.accept()
        with self.listener, connection:
            connection.settimeout(5)
            while not connection.recv(4096).endswith(b"\r\n\r\n"):
                pass
            connection.sendall(b"HTTP/1.1 200 OK\r\n" + ENDS[self.kind])
            if connection.recv(1) == b"":
                self.heard = time.monotonic()
            if self.rest:
                time.sleep(0.3)
                connection.sendall(self.rest)


def call(api: Api, act: Callable[[socket.socket], None]) -> tuple[float, bytes, list[Exchange], list[str]]:
    with RecordingProxy(Address("127.0.0.1", 0), Address(*api.listener.getsockname())) as proxy:
        client = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
        client.sendall(b"GET /report HTTP/1.1\r\nHost: x\r\n\r\n")
        got = b""
        while b"part" not in got:
            got += client.recv(4096)
        started = time.monotonic()
        act(client)
        if client.fileno() >= 0:
            while part := client.recv(4096):
                got += part
            client.close()
        api.thread.join()
        exchanges, errors = proxy.log.take()
        while not exchanges and not errors and time.monotonic() - started < 5:
            time.sleep(0.01)
            exchanges, errors = proxy.log.take()
    assert api.heard is not None
    return api.heard - started, got, exchanges, errors


def leave(client: socket.socket) -> None:
    client.close()


def reset(client: socket.socket) -> None:
    client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\0\0\0\0\0\0\0")
    client.close()


def stop_sending(client: socket.socket) -> None:
    client.shutdown(socket.SHUT_WR)


@pytest.mark.parametrize("act", [leave, reset])
@pytest.mark.parametrize("kind", ENDS)
def test_the_api_hears_at_once_and_the_row_stays_as_it_was(kind: str, act: Callable[[socket.socket], None]) -> None:
    """Regression: The API heard it only after a second, so a test that looked for it sooner failed."""
    seconds, _, exchanges, errors = call(Api(kind), act)
    assert seconds < 0.5
    if kind == "length":
        assert not exchanges
        assert len(errors) == 1
        assert "4 of 8 bytes" in errors[0]
    else:
        assert not errors
        assert [(row.response.status, row.response.body.data) for row in exchanges] == [(200, b"part")]


@pytest.mark.parametrize(
    ("kind", "rest"), [("chunked", b"4\r\nlast\r\n0\r\n\r\n"), ("length", b"last"), ("open", b"last")]
)
def test_a_client_that_only_stops_sending_gets_the_rest(kind: str, rest: bytes) -> None:
    seconds, got, exchanges, errors = call(Api(kind, rest), stop_sending)
    assert seconds < 0.2
    assert b"last" in got
    assert not errors
    assert [row.response.body.data for row in exchanges] == [b"partlast"]


def test_the_next_request_on_the_connection_does_not_end_the_answer() -> None:
    def api(listener: socket.socket) -> None:
        for path in (b"/1", b"/2"):
            connection, _ = listener.accept()
            with connection:
                while not connection.recv(4096).endswith(b"\r\n\r\n"):
                    pass
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n" + path)
                time.sleep(0.3)
                connection.setblocking(False)
                with pytest.raises(BlockingIOError):
                    connection.recv(1)
                connection.setblocking(True)
                connection.sendall(b"ok")

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=api, args=(listener,))
        thread.start()
        with RecordingProxy(Address("127.0.0.1", 0), Address(*listener.getsockname())) as proxy:
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
                client.sendall(b"GET /1 HTTP/1.1\r\nHost: x\r\n\r\n")
                got = b""
                while b"/1" not in got:
                    got += client.recv(4096)
                client.sendall(b"GET /2 HTTP/1.1\r\nHost: x\r\n\r\n")
                while b"/2ok" not in got:
                    got += client.recv(4096)
            thread.join()
    assert got.index(b"/1ok") < got.index(b"/2ok")
