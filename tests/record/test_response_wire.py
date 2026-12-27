import select
import socket
import struct
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from lesstests.api_traffic.request_response import Exchange
from lesstests.record.proxy import Address, RecordingProxy


class _Api(BaseHTTPRequestHandler):
    replies = {
        "/hints": (
            b"HTTP/1.1 102 Processing\r\n\r\nHTTP/1.1 103 Early Hints\r\nLink: </css>\r\n\r\n"
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        ),
        "/empty": b"HTTP/1.1 204 No Content\r\n\r\n",
        "/cached": b"HTTP/1.1 304 Not Modified\r\nContent-Length: 123\r\n\r\n",
        "/unknown-size": b"HTTP/1.1 304 Not Modified\r\n\r\n",
    }

    def do_GET(self) -> None:  # noqa: N802
        self.wfile.write(self.replies[self.path])


def _closing(reply: bytes) -> bytes:
    """Add the one header that the proxy owes a client that asked for the end of the connection.

    Returns:
        The same bytes with `Connection: close` in the final answer.
    """
    interim, status, rest = reply.rpartition(b"HTTP/1.1 ")
    line, end, rest = rest.partition(b"\r\n")
    return interim + status + line + end + b"Connection: close\r\n" + rest


@pytest.fixture
def api() -> Iterator[Address]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield Address("127.0.0.1", server.server_port)
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    ("path", "status"), [("/hints", 200), ("/empty", 204), ("/cached", 304), ("/unknown-size", 304)]
)
def test_proxy_keeps_response_headers_and_logs_only_the_final_answer(api: Address, path: str, status: int) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
            client.sendall(f"GET {path} HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n".encode())
            with client.makefile("rb") as stream:
                assert stream.read() == _closing(_Api.replies[path])
        exchanges, errors = proxy.log.take()
    assert not errors
    assert [entry.response.status for entry in exchanges] == [status]


@pytest.mark.parametrize(("count", "expected"), [(99, 200), (100, 200), (101, 502)])
def test_interim_limit_does_not_count_the_final_reply(
    api: Address, count: int, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    hints = b"HTTP/1.1 103 Early Hints\r\n\r\n" * count
    monkeypatch.setitem(_Api.replies, "/many", hints + b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
            client.sendall(b"GET /many HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            with client.makefile("rb") as stream:
                reply = stream.read()
        exchanges, errors = proxy.log.take()
    assert f"HTTP/1.1 {expected} ".encode() in reply
    assert len(exchanges) == (expected == 200)
    assert len(errors) == (expected == 502)


@pytest.mark.parametrize("framing", ["chunked", "length", "close"])
def test_client_receives_an_event_before_the_service_finishes(
    api: Address, monkeypatch: pytest.MonkeyPatch, framing: str
) -> None:
    release = threading.Event()
    first, last = b"data: 1\n\n", b"data: 2\n\n"

    def reply(handler: _Api) -> None:
        handler.send_response_only(200)
        handler.send_header("Content-Type", "text/event-stream")
        if framing == "chunked":
            handler.send_header("Transfer-Encoding", "chunked")
            handler.send_header("Trailer", "X-Total")
        elif framing == "length":
            handler.send_header("Content-Length", str(len(first + last)))
        handler.end_headers()
        handler.wfile.write(b"9\r\n" + first + b"\r\n" if framing == "chunked" else first)
        release.wait(5)
        handler.wfile.write(b"9\r\n" + last + b"\r\n0\r\nX-Total: 2\r\n\r\n" if framing == "chunked" else last)

    monkeypatch.setattr(_Api, "do_GET", reply)
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=2) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(b"GET /events HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
        try:
            assert stream.readline().startswith(b"HTTP/1.1 200")
            while stream.readline().strip():
                pass
            if framing == "chunked":
                assert stream.readline() == b"9\r\n"
            assert stream.read(len(first)) == first
        finally:
            release.set()
        tail = stream.read()
        if framing == "chunked":
            assert tail == b"\r\n9\r\n" + last + b"\r\n0\r\nX-Total: 2\r\n\r\n"
        else:
            assert tail == last
        exchanges, errors = proxy.log.take()
    assert not errors
    assert [entry.response.body.data for entry in exchanges] == [first + last]


def test_proxy_keeps_the_whole_answer_when_the_client_stops_reading(
    api: Address, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    logged = threading.Event()

    def reply(handler: _Api) -> None:
        handler.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\none\r\n")
        release.wait(5)
        handler.wfile.write(b"3\r\ntwo\r\n5\r\nthree\r\n0\r\n\r\n")

    monkeypatch.setattr(_Api, "do_GET", reply)
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        add = proxy.log.add

        def record(exchange: Exchange) -> None:
            add(exchange)
            logged.set()

        monkeypatch.setattr(proxy.log, "add", record)
        try:
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=2) as client:
                client.sendall(b"GET /stream HTTP/1.1\r\nHost: local\r\n\r\n")
                data = b""
                while b"one" not in data:
                    part = client.recv(4096)
                    assert part
                    data += part
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        finally:
            release.set()
        assert logged.wait(3)
        exchanges, _ = proxy.log.take()
        assert [entry.response.body.data for entry in exchanges] == [b"onetwothree"]


def test_broken_stream_closes_without_a_second_status_or_a_successful_record(
    api: Address, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reply(handler: _Api) -> None:
        handler.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\none\r\n")

    monkeypatch.setattr(_Api, "do_GET", reply)
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=2) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(b"GET /stream HTTP/1.1\r\nHost: local\r\n\r\n")
        assert stream.read() == b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\none\r\n"
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert len(errors) == 1
    assert errors[0].startswith("GET /stream")


@pytest.mark.parametrize("mode", ["silent", "active", "stop"])
def test_open_stream_is_recorded_and_released_after_disconnect_or_stop(
    api: Address, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    finished = threading.Event()
    release = threading.Event()

    def reply(handler: _Api) -> None:
        handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n")
        handler.wfile.write(b"3\r\none\r\n")
        try:
            while not release.wait(0.03):
                if mode == "active":
                    handler.wfile.write(b"3\r\ntwo\r\n")
                if select.select([handler.connection], [], [], 0)[0] and not handler.connection.recv(1):
                    break
        except ConnectionError:
            pass
        finally:
            finished.set()

    monkeypatch.setattr(_Api, "do_GET", reply)
    proxy = RecordingProxy(Address("127.0.0.1", 0), api)
    with proxy, socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
        try:
            client.sendall(b"GET /events HTTP/1.1\r\nHost: local\r\n\r\n")
            data = b""
            while b"one" not in data:
                part = client.recv(4096)
                assert part
                data += part
            if mode == "stop":
                proxy.stop()
            else:
                client.close()
            assert finished.wait(3)
            proxy.stop()
            exchanges, _ = proxy.log.take()
            assert len(exchanges) == 1
            assert exchanges[0].response.body.data.startswith(b"one")
        finally:
            release.set()


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        (b"//pets/2?", b"//pets/2?"),
        (b"http://local/pets?", b"/pets?"),
        (b"http://local?", b"/?"),
        (b"/pets/\xff?q=\x81", b"/pets/\xff?q=\x81"),
        (b"/caf\xc3\xa0", b"/caf\xc3\xa0"),
        (b"/caf\xc3\xa0/menu", b"/caf\xc3\xa0/menu"),
        (b"/raw/\x85?q=\xa0", b"/raw/\x85?q=\xa0"),
    ],
)
def test_request_target_keeps_its_original_bytes(
    api: Address, monkeypatch: pytest.MonkeyPatch, target: bytes, expected: bytes
) -> None:
    def reply(handler: _Api) -> None:
        # Read the request line directly so the test server cannot normalize the target.
        received = handler.rfile.readline().split(b" ")[1]
        while handler.rfile.readline().strip():
            pass
        handler.close_connection = True
        handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(received) + received)

    monkeypatch.setattr(_Api, "handle_one_request", reply)
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(b"GET " + target + b" HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
        assert stream.read().partition(b"\r\n\r\n")[2] == expected
        exchanges, errors = proxy.log.take()
    assert not errors
    assert [entry.request.target.encode("latin-1") for entry in exchanges] == [expected]


@pytest.mark.parametrize(("asked", "status"), [(True, 501), (False, 502)])
def test_protocol_switch_is_reported_instead_of_recorded_as_a_success(
    api: Address, monkeypatch: pytest.MonkeyPatch, asked: bool, status: int
) -> None:
    """Requirement: A fault needs whole answers, so it excludes WebSockets. An unasked switch is an error."""
    from lesstests.api_traffic.api_specification import ApiDescription, Operation
    from lesstests.faults.fault_injector import ProxyFault
    from lesstests.faults.fault_types import FaultFamily

    description = ApiDescription([Operation("GET", "/chat", frozenset())], [])
    fault = ProxyFault(description, FaultFamily("GET /chat", None, 200, (), "status")) if asked else None
    monkeypatch.setitem(
        _Api.replies, "/chat", b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n"
    )
    with (
        RecordingProxy(Address("127.0.0.1", 0), api, fault=fault) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client,
        client.makefile("rb") as stream,
    ):
        upgrade = b"Upgrade: websocket\r\nConnection: Upgrade\r\n" if asked else b""
        client.sendall(b"GET /chat HTTP/1.1\r\nHost: local\r\n" + upgrade + b"\r\n")
        assert stream.readline().startswith(f"HTTP/1.1 {status}".encode())
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert len(errors) == 1
    assert errors[0].startswith("GET /chat")
    assert "upgrade" in errors[0].lower()


def test_declared_request_trailers_reach_the_service(api: Address, monkeypatch: pytest.MonkeyPatch) -> None:
    def reply(handler: _Api) -> None:
        if handler.headers.get("Transfer-Encoding") == "chunked":
            chunk = handler.rfile.read(13)
            trailer = handler.rfile.readline()
            result = chunk + trailer
        else:
            result = b"no chunk framing"
        handler.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(result) + result)

    monkeypatch.setattr(_Api, "do_GET", reply)
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(
            b"GET /upload HTTP/1.1\r\nHost: local\r\nConnection: close\r\nTransfer-Encoding: chunked\r\n"
            b"Trailer: Host, X-Count\r\n\r\n5\r\nhello\r\n0\r\nHost: other\r\nX-Count: 1\r\n\r\n"
        )
        assert stream.read().partition(b"\r\n\r\n")[2] == b"5\r\nhello\r\n0\r\nX-Count: 1\r\n"
        exchanges, errors = proxy.log.take()
    assert not errors
    assert exchanges[0].request.body.data == b"hello"


def test_unexpected_protocol_switch_is_an_upstream_error(api: Address, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(_Api.replies, "/switch", b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n\r\n")
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(b"GET /switch HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
        assert stream.readline().startswith(b"HTTP/1.1 502")
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert errors == ["GET /switch: Protocol upgrades are not supported"]


@pytest.mark.parametrize("kind", ["wire", "fault"])
def test_chunked_answer_is_edited_before_reaching_the_client(
    api: Address, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from lesstests.api_traffic.api_specification import ApiDescription, Operation
    from lesstests.faults.fault_injector import ProxyFault
    from lesstests.faults.fault_types import FaultFamily
    from lesstests.wire.plan import Change, Edit, Place, WirePlan
    from lesstests.wire.session import WireSession

    description = ApiDescription([Operation("GET", "/pets", frozenset())], [])
    response = (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\n"
        b'B\r\n{"id":"42"}\r\n0\r\n\r\n'
    )
    monkeypatch.setitem(_Api.replies, "/pets?id=42", response)
    fault = ProxyFault(description, FaultFamily("GET /pets", None, 200, (), "status")) if kind == "fault" else None
    with RecordingProxy(Address("127.0.0.1", 0), api, fault=fault) as proxy:
        if kind == "wire":
            edit = Edit(0, "GET /pets", Change(Place("query", ("id", 0)), "42"))
            proxy.wire(WireSession(WirePlan((edit,), translate_back=True), description))
        target = "/pets?id=42" if fault else "/pets?id=12"
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
            client.sendall(f"GET {target} HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n".encode())
            with client.makefile("rb") as stream:
                reply = stream.read()
    assert reply.startswith(b"HTTP/1.1 400" if fault else b"HTTP/1.1 200")
    assert reply.endswith(b'{"id":"42"}' if fault else b'{"id":"12"}')


def test_extra_requests_do_not_send_their_interim_replies_to_the_client(
    api: Address, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.api_traffic.api_specification import ApiDescription, Operation
    from lesstests.wire.plan import Change, Extra, Place, WirePlan
    from lesstests.wire.session import WireSession

    description = ApiDescription([Operation("GET", "/pets", frozenset())], [])
    extra = Extra(0, "GET /pets", (Change(Place("query", ("id", 0)), "2"),))
    session = WireSession(WirePlan(extras=(extra,)), description)
    reply = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
    monkeypatch.setitem(_Api.replies, "/pets?id=1", reply)
    monkeypatch.setitem(_Api.replies, "/pets?id=2", _Api.replies["/hints"])
    with RecordingProxy(Address("127.0.0.1", 0), api) as proxy:
        proxy.wire(session)
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
            client.sendall(b"GET /pets?id=1 HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
            with client.makefile("rb") as stream:
                assert stream.read() == _closing(reply)
    assert len(session.log()["extras"]) == 1


def test_streaming_respects_the_server_buffer_setting(api: Address, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.record.proxy import _LoggingServer

    monkeypatch.setattr(_LoggingServer, "buffer_response", property(lambda self: True))
    monkeypatch.setitem(
        _Api.replies, "/buffer", b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\r\n0\r\n\r\n"
    )
    with (
        RecordingProxy(Address("127.0.0.1", 0), api) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client,
        client.makefile("rb") as stream,
    ):
        client.sendall(b"GET /buffer HTTP/1.1\r\nHost: local\r\nConnection: close\r\n\r\n")
        assert stream.read() == _closing(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
