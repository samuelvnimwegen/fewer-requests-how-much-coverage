import http.client
import socket
import time
from collections.abc import Iterator

import pytest
from conftest import NoteApi

from lesstests.http_exchange import HttpResponse
from lesstests.recording import Outcome, RecordedTest
from lesstests.recording_proxy import RecordingProxy
from lesstests.suite_run import RunJournal, RunSettings

OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


class ProxyClient:
    """Sends raw bytes through a proxy while one test runs."""

    def __init__(self, upstream: str) -> None:
        self.journal = RunJournal(RunSettings([], upstream))
        self.journal.start("test")
        self.proxy = RecordingProxy(0, upstream, self.journal)

    @property
    def test(self) -> RecordedTest:
        return self.journal.tests["test"]

    def open(self, request: bytes) -> socket.socket:
        connection = socket.create_connection(("127.0.0.1", self.proxy.server_port), timeout=5)
        connection.sendall(request)
        return connection

    def send(self, line: str, headers: bytes = b"", body: bytes = b"") -> bytes:
        """Send one request and read until the proxy closes the connection."""
        head = f"{line} HTTP/1.1\r\nHost: notes.test\r\nConnection: close\r\n".encode() + headers + b"\r\n"
        with self.open(head + body) as connection, connection.makefile("rb") as answer:
            return answer.read()


@pytest.fixture
def client(api: NoteApi) -> Iterator[ProxyClient]:
    sender = ProxyClient(f"{api.url}/base/")
    with sender.proxy:
        yield sender


@pytest.mark.parametrize(
    ("line", "headers", "body", "sent_target", "sent_headers", "sent_body"),
    [
        ("GET /a?q=%20&r=[1]|{x}&s=%zz&&t", b"", b"", "/a?q=%20&r=[1]|{x}&s=%zz&&t", [], b""),
        ("GET /é?q=é", b"X-Name: \xc3\xa9\r\n", b"", "/%C3%A9?q=%C3%A9", [("X-Name", "Ã©")], b""),
        ("GET http://notes.test:1/a?b=http://c/d", b"", b"", "/a?b=http://c/d", [], b""),
        ("GET /a", b"X: 1\r\nX: 2\r\n", b"", "/a", [("X", "1"), ("X", "2")], b""),
        (
            "GET /a",
            b"Accept-Encoding: gzip, br;q=0.5, zstd\r\n",
            b"",
            "/a",
            [("Accept-Encoding", "gzip, identity;q=0.5, identity")],
            b"",
        ),
        (
            "POST /a",
            b"Transfer-Encoding: chunked\r\n",
            b"3\r\nabc\r\n2;x=1\r\nde\r\n0\r\nTrailer: 1\r\n\r\n",
            "/a",
            [("Content-Length", "5")],
            b"abcde",
        ),
        (
            "POST /a",
            b"Expect: 100-continue\r\nContent-Length: 2\r\n",
            b"\xff\x00",
            "/a",
            [("Expect", "100-continue"), ("Content-Length", "2")],
            b"\xff\x00",
        ),
    ],
)
def test_the_api_gets_the_request_the_test_sent(
    client: ProxyClient,
    api: NoteApi,
    line: str,
    headers: bytes,
    body: bytes,
    sent_target: str,
    sent_headers: list[tuple[str, str]],
    sent_body: bytes,
) -> None:
    api.raw["/base" + sent_target.partition("?")[0]] = OK

    assert client.send(line, headers, body).endswith(b"\r\n\r\nok")

    method = line.partition(" ")[0]
    expected = [("Host", "notes.test"), *sent_headers]
    assert api.seen == [(f"{method} /base{sent_target} HTTP/1.1", expected, sent_body)]
    (exchange,) = client.test.exchanges
    assert (exchange.request.target, exchange.request.body) == (sent_target, sent_body)


@pytest.mark.parametrize(
    ("method", "answer", "received", "recorded"),
    [
        (
            "GET",
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nSet-Cookie: a=1\r\nSet-Cookie: b=2\r\n\r\n"
            b"3\r\nabc\r\n0\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nSet-Cookie: a=1\r\nSet-Cookie: b=2\r\nContent-Length: 3\r\n\r\nabc",
            b"abc",
        ),
        ("GET", b"HTTP/1.0 200 \xe9\r\n\r\nto the end", None, b"to the end"),
        ("HEAD", b"HTTP/1.1 200 OK\r\nContent-Length: 12\r\n\r\n", None, b""),
        ("DELETE", b"HTTP/1.1 204 No Content\r\nX: 1\r\n\r\n", None, b""),
        ("GET", b"HTTP/1.1 304 Not Modified\r\nContent-Length: 9\r\n\r\n", None, b""),
        ("GET", b"HTTP/1.1 100 Continue\r\n\r\n" + OK, OK, b"ok"),
    ],
)
def test_the_test_gets_the_answer_the_api_sent(
    client: ProxyClient, api: NoteApi, method: str, answer: bytes, received: bytes | None, recorded: bytes
) -> None:
    api.raw["/base/a"] = answer

    if method == "GET" and received is None and b"to the end" in answer:
        received = b"HTTP/1.1 200 \xe9\r\nContent-Length: 10\r\n\r\nto the end"
    assert client.send(f"{method} /a") == (received or answer)
    assert [exchange.response.body for exchange in client.test.exchanges] == [recorded]


@pytest.mark.parametrize(
    ("answer", "headers", "error"),
    [
        (b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\n\r\nabc", b"", "IncompleteRead"),
        (b"", b"", "RemoteDisconnected"),
        (OK, b"Connection: Upgrade\r\nUpgrade: websocket\r\n", "WebSocket"),
    ],
)
def test_a_request_without_a_full_answer_is_an_error_and_no_exchange(
    client: ProxyClient, api: NoteApi, answer: bytes, headers: bytes, error: str
) -> None:
    api.raw["/base/a"] = answer

    received = client.send("GET /a?secret=1", headers)

    assert received.startswith(b"HTTP/1.1 502 ") and error.encode() in received
    assert not client.test.exchanges
    assert [text.partition(": ")[0] for text in client.test.errors] == ["GET /a"] and error in client.test.errors[0]


def test_a_refused_connection_is_an_error() -> None:
    client = ProxyClient("127.0.0.1:1")
    with client.proxy:
        assert b"ConnectionRefusedError" in client.send("GET /a")
    assert len(client.test.errors) == 1


def test_an_ipv6_upstream_works() -> None:
    class Ipv6Api(NoteApi):
        address_family = socket.AF_INET6

        def server_bind(self) -> None:
            self.server_address = ("::1", 0)
            super().server_bind()

    with Ipv6Api() as api:
        client = ProxyClient(f"http://[::1]:{api.server_port}")
        with client.proxy:
            assert client.send("GET /notes").endswith(b'{"notes": []}')


@pytest.mark.parametrize("upstream", ["ftp://notes.test", "http://", "127.0.0.1:80a"])
def test_a_wrong_upstream_is_refused(upstream: str) -> None:
    with pytest.raises(ValueError, match="(?i)upstream|port"):
        ProxyClient(upstream)


def test_many_requests_on_one_connection_are_fast(client: ProxyClient) -> None:
    connection = http.client.HTTPConnection("127.0.0.1", client.proxy.server_port)
    started = time.monotonic()
    for _ in range(50):
        connection.request("GET", "/notes")
        assert connection.getresponse().read() == b'{"notes": []}'
    connection.close()

    # With Nagle's algorithm on, every answer waits 40 ms, which makes 2 seconds.
    assert time.monotonic() - started < 1
    assert len(client.test.exchanges) == 50


def test_an_endless_event_stream_reaches_the_test_live(api: NoteApi) -> None:
    client = ProxyClient(api.url)
    with client.proxy:
        with client.open(b"GET /events HTTP/1.1\r\nHost: x\r\n\r\n") as connection, connection.makefile("rb") as answer:
            lines = [answer.readline() for _ in range(6)]
        assert lines[0] == b"HTTP/1.1 200 OK\r\n" and lines[4:] == [b"data: tick\n", b"\n"]

        # The proxy notices on its next write that the test left.
        while client.proxy.waiting:
            time.sleep(0.01)
    assert client.test.exchanges[0].response.body.startswith(b"data: tick\n\n")


def test_a_late_answer_belongs_to_the_test_that_asked(api: NoteApi) -> None:
    client = ProxyClient(api.url)
    with client.proxy:
        client.open(b"POST /slow HTTP/1.1\r\nHost: x\r\n\r\n").close()
        while not api.seen:
            time.sleep(0.01)
        client.journal.end("test", Outcome.PASSED)
        client.journal.start("next")
        api.release.set()
        while client.proxy.waiting:
            time.sleep(0.01)
        client.send("GET /notes")
    assert [exchange.request.target for exchange in client.test.exchanges] == ["/slow"]
    assert [exchange.request.target for exchange in client.journal.tests["next"].exchanges] == ["/notes"]


def test_a_request_still_open_at_the_end_is_an_error(api: NoteApi) -> None:
    client = ProxyClient(api.url)
    with client.proxy, client.open(b"GET /slow HTTP/1.1\r\nHost: x\r\n\r\n"):
        while not api.seen:
            time.sleep(0.01)
    assert client.test.errors == ["GET /slow: no full answer before the run ended"]


def test_a_changed_answer_goes_to_the_test_and_the_real_one_in_the_recording(client: ProxyClient) -> None:
    client.proxy.change = lambda exchange: HttpResponse(500, "Broken", body=exchange.response.body[:3])
    assert client.send("GET /notes") == b'HTTP/1.1 500 Broken\r\nContent-Length: 3\r\n\r\n{"n'
    assert client.test.exchanges[0].response.status == 200
