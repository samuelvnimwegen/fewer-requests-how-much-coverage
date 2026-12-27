import contextlib
import socket
import struct
import threading
import time
from collections.abc import Callable, Generator

import pytest

from lesstests.record.proxy import Address, ExchangeLog, RecordingProxy

CHUNKED = b"Transfer-Encoding: chunked\r\n"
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
        assert client.recv(10) == b""
        [(status, _)] = _rows(log)
    assert status == 413


def test_an_answer_comes_back_while_the_test_still_sends() -> None:
    received = []

    def api(connection: socket.socket) -> None:
        _until(connection, b"\r\n\r\n")
        connection.sendall(_answer(b"401 Unauthorized"))
        received.append(_until(connection, b"end"))

    with _proxy(api) as (client, log):
        client.sendall(_head(b"Content-Length: 8\r\n") + b"start")
        assert _until(client, b"no").startswith(b"HTTP/1.1 401")
        client.sendall(b"end")
        assert _rows(log) == [(401, b"startend")]
    assert b"".join(received).endswith(b"end")


def test_a_client_that_gives_up_after_an_early_answer_is_recorded() -> None:
    def api(connection: socket.socket) -> None:
        _until(connection, b"\r\n\r\n")
        connection.sendall(_answer(b"401 Unauthorized"))
        while connection.recv(100):
            pass

    with _proxy(api) as (client, log):
        client.sendall(_head(b"Content-Length: 8\r\n") + b"start")
        assert _until(client, b"no").startswith(b"HTTP/1.1 401")
        client.close()
        assert _rows(log) == [(401, b"start")]


def test_both_sides_can_stream_at_the_same_time() -> None:
    def api(connection: socket.socket) -> None:
        data = _until(connection, b"\r\n\r\n")
        connection.sendall(b"HTTP/1.1 200 OK\r\n" + CHUNKED + b"\r\n")
        for part in (b"one", b"two"):
            data += b"" if part in data else _until(connection, part)
            connection.sendall(b"3\r\n" + part.upper() + b"\r\n")
        _until(connection, b"0\r\nX-Sum: 9\r\n\r\n")
        connection.sendall(b"0\r\n\r\n")

    with _proxy(api) as (client, log):
        client.sendall(_head(CHUNKED, b"Trailer: X-Sum\r\n"))

        # Node sends the end of a chunk together with the next one.
        for part in (b"3\r\none", b"\r\n3\r\ntwo"):
            client.sendall(part)
            _until(client, part[-3:].upper())
        client.sendall(b"\r\n0\r\nX-Sum: 9\r\n\r\n")
        _until(client, b"0\r\n\r\n")
        assert _rows(log) == [(200, b"onetwo")]


def test_the_api_sees_a_slow_upload_as_it_arrives() -> None:
    """Requirement: A time limit of the API runs from the first byte, as it does without the proxy."""
    seen = threading.Event()

    def api(connection: socket.socket) -> None:
        assert b"first" in _until(connection, b"first")
        seen.set()
        _until(connection, b"last")
        connection.sendall(_answer(b"200 OK"))

    with _proxy(api) as (client, log):
        client.sendall(_head(b"Content-Length: 9\r\n") + b"first")
        assert seen.wait(3)
        client.sendall(b"last")
        assert _until(client, b"no").startswith(b"HTTP/1.1 200")
        assert _rows(log) == [(200, b"firstlast")]


def test_the_connection_stays_usable_after_a_slow_upload() -> None:
    def api(connection: socket.socket) -> None:
        assert _until(connection, b"late").endswith(b"\r\nContent-Length: 8\r\n\r\nverylate")
        connection.sendall(_answer(b"200 OK"))

    with _proxy(api) as (client, log):
        client.sendall(_head(b"Content-Length: 8\r\n"))
        time.sleep(0.1)
        client.sendall(b"very")
        time.sleep(0.1)
        client.sendall(b"late")
        assert _until(client, b"no").startswith(b"HTTP/1.1 200")
        assert _rows(log) == [(200, b"verylate")]
        client.sendall(b"BAD\r\n\r\n")

        # Python 3.12 answers a line without a version in the HTTP/0.9 form, so there is no status line.
        assert b"400" in client.recv(4096)


@pytest.mark.parametrize("rest", [b"", b"zz\r\n"])
def test_a_slow_upload_that_breaks_off_is_never_complete_for_the_api(rest: bytes) -> None:
    begun, ended = threading.Event(), threading.Event()

    def api(connection: socket.socket) -> None:
        with contextlib.suppress(ConnectionError):
            data = _until(connection, b"one\r\n")
            begun.set()
            while part := connection.recv(4096):
                data += part
            assert b"0\r\n\r\n" not in data
        ended.set()

    with _proxy(api) as (client, log):
        client.sendall(_head(CHUNKED) + b"3\r\none\r\n")
        assert begun.wait(5)
        client.sendall(rest)
        client.shutdown(socket.SHUT_WR)
        assert _until(client, b"\r\n\r\n").startswith(b"HTTP/1.1 400")
        assert ended.wait(5)
        exchanges, errors = log.take()
    assert not exchanges
    assert "unreadable request body" in errors[0]


def test_an_unreachable_api_still_gives_a_502_for_a_slow_upload(refused_port: int) -> None:
    with (
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", refused_port)) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(_head(b"Content-Length: 8\r\n") + b"start")
        assert _until(client, b"\r\n\r\n").startswith(b"HTTP/1.1 502")
        client.shutdown(socket.SHUT_WR)
        assert len(proxy.log.take()[1]) == 1


EXPECT = b"Expect: 100-continue\r\n"


@pytest.mark.parametrize("asks", [True, False])
def test_the_api_decides_about_an_expected_body(asks: bool) -> None:
    """Requirement: RFC 9110 section 10.1.1. The proxy says 100 only when the API does."""

    def api(connection: socket.socket) -> None:
        assert _until(connection, b"\r\n\r\n").endswith(b"\r\n\r\n")
        if asks:
            connection.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
        _until(connection, b"body")
        connection.sendall(_answer(b"200 OK"))

    with _proxy(api) as (client, log):
        client.sendall(_head(EXPECT, b"Content-Length: 4\r\n"))
        if asks:
            assert _until(client, b"\r\n\r\n") == b"HTTP/1.1 100 Continue\r\n\r\n"
        else:
            client.settimeout(0.3)
            with pytest.raises(TimeoutError):
                client.recv(1)
            client.settimeout(5)
        client.sendall(b"body")
        assert _until(client, b"no").startswith(b"HTTP/1.1 200")
        assert _rows(log) == [(200, b"body")]


def test_an_api_can_refuse_an_expected_body() -> None:
    def api(connection: socket.socket) -> None:
        assert _until(connection, b"\r\n\r\n").endswith(b"\r\n\r\n")
        connection.sendall(_answer(b"417 Expectation Failed"))

    with _proxy(api) as (client, log):
        client.sendall(_head(EXPECT, b"Content-Length: 4\r\n"))
        assert _until(client, b"no") == _answer(b"417 Expectation Failed").replace(
            b"Content", b"Connection: close\r\nContent"
        )
        client.close()
        assert _rows(log) == [(417, b"")]
