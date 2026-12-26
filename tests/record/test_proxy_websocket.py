import contextlib
import json
import socket
import struct
import threading
import time
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from lesstests.record.proxy import Address, LoopbackProxy, RecordingProxy, _ForwardingHandler
from lesstests.suite.watch import Watch

ASK = (
    b"GET /chat?room=1 HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: keep-alive, upgrade\r\n"
    b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n"
)
SWITCH = (
    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
    b"Sec-WebSocket-Accept: abc\r\n\r\n"
)
FRAMES = bytes(range(256)) * 3


def _head(connection: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        part = connection.recv(1)
        assert part
        data += part
    return data


def _exactly(connection: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        part = connection.recv(size - len(data))
        assert part
        data += part
    return data


@contextlib.contextmanager
def _api(serve: Callable[[socket.socket], None]) -> Generator[Address]:
    """Run one connection in a thread and pass on what it found wrong.

    Yields:
        The address of the API.

    Raises:
        errors: What the thread raised.
    """
    errors: list[BaseException] = []

    def run() -> None:
        try:
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(5)
                serve(connection)
        except BaseException as error:  # noqa: BLE001
            errors.append(error)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        yield Address("127.0.0.1", listener.getsockname()[1])
        thread.join(6)
    if errors:
        raise errors[0]


@pytest.mark.parametrize("early", [False, True])
def test_bytes_go_both_ways_untouched(early: bool) -> None:
    """Requirement: No byte is lost, not even one that comes in the same packet as the headers."""

    def serve(connection: socket.socket) -> None:
        head = _head(connection)
        assert head.startswith(b"GET /chat?room=1 HTTP/1.1\r\n")
        for line in (b"Upgrade: websocket", b"Connection: upgrade", b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ=="):
            assert head.count(b"\r\n" + line + b"\r\n") == 1
        connection.sendall(SWITCH + (b"hello" if early else b""))
        assert _exactly(connection, len(FRAMES)) == FRAMES
        connection.sendall(FRAMES[::-1])
        assert connection.recv(1) == b""

    with (
        _api(serve) as api,
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(ASK + (FRAMES if early else b""))
        head = _head(client)
        assert head.startswith(b"HTTP/1.1 101 Switching Protocols\r\n")
        for line in (b"Upgrade: websocket", b"Connection: Upgrade", b"Sec-WebSocket-Accept: abc"):
            assert head.count(b"\r\n" + line + b"\r\n") == 1

        # The row has to be there while the connection is still open.
        exchanges, errors = proxy.log.take()
        assert [(entry.request.target, entry.response.status) for entry in exchanges] == [("/chat?room=1", 101)]
        assert not errors
        if early:
            assert _exactly(client, 5) == b"hello"
        else:
            client.sendall(FRAMES)
        assert _exactly(client, len(FRAMES)) == FRAMES[::-1]
        client.close()
        time.sleep(0.1)
        assert proxy.log.take() == ([], [])


def test_both_sides_can_send_much_at_the_same_time() -> None:
    size = 5_000_000

    def serve(connection: socket.socket) -> None:
        _head(connection)
        connection.sendall(SWITCH)
        sender = threading.Thread(target=connection.sendall, args=(b"a" * size,), daemon=True)
        sender.start()
        assert _exactly(connection, size) == b"c" * size
        sender.join()
        connection.sendall(b"!")

    with (
        _api(serve) as api,
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(ASK)
        _head(client)
        sender = threading.Thread(target=client.sendall, args=(b"c" * size,), daemon=True)
        sender.start()
        assert _exactly(client, size) == b"a" * size
        sender.join()

        # Leaving the block stops the proxy, which cuts bytes that are still on their way.
        assert _exactly(client, 1) == b"!"


def test_the_end_of_a_connection_goes_on_as_it_was() -> None:
    """Requirement: A closed sending side leaves the other way open, and a reset stays a reset."""

    def serve(connection: socket.socket) -> None:
        _head(connection)
        connection.sendall(SWITCH)
        assert connection.recv(10) == b"last"
        assert connection.recv(10) == b""
        connection.sendall(b"answer")
        time.sleep(0.1)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    with (
        _api(serve) as api,
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(ASK)
        _head(client)
        client.sendall(b"last")
        client.shutdown(socket.SHUT_WR)
        assert _exactly(client, 6) == b"answer"
        with pytest.raises(ConnectionResetError):
            client.recv(1)


def test_a_refusal_is_a_normal_answer() -> None:
    def serve(connection: socket.socket) -> None:
        _head(connection)
        connection.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 2\r\n\r\nno")

    with (
        _api(serve) as api,
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(ASK)
        assert _head(client).startswith(b"HTTP/1.1 401 ")
        assert _exactly(client, 2) == b"no"
        ((exchange,), errors) = proxy.log.take()
        assert (exchange.response.status, exchange.response.body.data, errors) == (401, b"no", [])


@pytest.mark.parametrize("tunnel", [False, True])
def test_a_client_with_a_proxy_setting_gets_through(tunnel: bool) -> None:
    def serve(connection: socket.socket) -> None:
        assert _head(connection).startswith(b"GET /chat?room=1 HTTP/1.1\r\n")
        connection.sendall(SWITCH)
        connection.sendall(_exactly(connection, 4))

    with (
        _api(serve) as api,
        LoopbackProxy(Address("127.0.0.1", 0)) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        host = f"127.0.0.1:{api.port}"
        ask = ASK.replace(b"Host: 127.0.0.1", f"Host: {host}".encode())
        if tunnel:
            client.sendall(f"CONNECT {host} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
            assert _head(client).startswith(b"HTTP/1.1 200")
        else:
            ask = ask.replace(b"/chat", f"http://{host}/chat".encode(), 1)
        client.sendall(ask)
        assert _head(client).startswith(b"HTTP/1.1 101 ")
        client.sendall(b"ping")
        assert _exactly(client, 4) == b"ping"
        assert [entry.response.status for entry in proxy.log.take()[0]] == [101]


@pytest.mark.parametrize("fixed", [False, True])
def test_a_client_may_ask_a_proxy_for_a_ws_address(fixed: bool) -> None:
    """Regression: aiohttp sends the whole ws address to a proxy, and only http was accepted."""
    seen: list[bytes] = []

    def serve(connection: socket.socket) -> None:
        seen.append(_head(connection))
        connection.sendall(SWITCH)

    with (
        _api(serve) as api,
        RecordingProxy(Address("127.0.0.1", 0), api) if fixed else LoopbackProxy(Address("127.0.0.1", 0)) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        host = f"127.0.0.1:{api.port}".encode()
        client.sendall(ASK.replace(b"/chat", b"ws://" + host + b"/chat", 1).replace(b"127.0.0.1\r", host + b"\r", 1))
        assert _head(client).startswith(b"HTTP/1.1 101 ")
    assert seen[0].startswith(b"GET /chat?room=1 HTTP/1.1\r\n")


def test_stopping_watch_ends_an_open_websocket(tmp_path: Path) -> None:
    def serve(connection: socket.socket) -> None:
        _head(connection)
        connection.sendall(SWITCH)
        assert connection.recv(1) == b""

    with _api(serve) as api:
        with (
            Watch(Address("127.0.0.1", 0), api, tmp_path) as watch,
            socket.create_connection(("127.0.0.1", watch.port), timeout=5) as client,
        ):
            client.sendall(ASK)
            _head(client)
            started = time.monotonic()
            watch.__exit__(None, None, None)
            assert client.recv(1) == b""
            assert time.monotonic() - started < 2
        rows = [json.loads(line) for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    assert [(row["method"], row["target"], row["status"]) for row in rows] == [("GET", "/chat?room=1", 101)]


def test_a_client_that_leaves_before_the_switch_is_recorded_and_frees_the_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Requirement: A lost 101 ends like any other lost answer, and the API hears that the client left."""
    gone = threading.Event()
    ended = threading.Event()

    def broken(*_: object) -> None:
        raise ConnectionResetError("client left")

    def serve(connection: socket.socket) -> None:
        _head(connection)
        assert gone.wait(5)
        connection.sendall(SWITCH)
        with contextlib.suppress(ConnectionResetError):
            assert connection.recv(1) == b""
        ended.set()

    with _api(serve) as api, RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        monkeypatch.setattr(_ForwardingHandler, "_send_response", broken)
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client:
            client.sendall(ASK)
            client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        gone.set()
        assert ended.wait(5)

        # The API can hear it before the row is written.
        exchanges, errors = proxy.log.take()
        limit = time.monotonic() + 5
        while not errors and time.monotonic() < limit:
            time.sleep(0.01)
            more, errors = proxy.log.take()
            exchanges += more
    assert [entry.response.status for entry in exchanges] == [101]
    assert len(errors) == 1
    assert "response write failed: client left" in errors[0]


@pytest.mark.parametrize("option", ["Upgrade", "Upgrade, close"])
def test_an_accepted_websocket_never_says_close(option: str) -> None:
    """Requirement: The close header of a normal answer would end the WebSocket at once."""

    def serve(connection: socket.socket) -> None:
        _head(connection)
        connection.sendall(SWITCH)
        assert _exactly(connection, 4) == b"ping"
        connection.sendall(b"pong")

    with (
        _api(serve) as api,
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(ASK.replace(b"Connection: keep-alive, upgrade", b"Connection: " + option.encode()))
        head = _head(client).lower()
        assert head.count(b"connection:") == 1
        assert b"close" not in head
        client.sendall(b"ping")
        assert _exactly(client, 4) == b"pong"
