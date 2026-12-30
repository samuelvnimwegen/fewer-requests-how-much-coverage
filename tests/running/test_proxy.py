import http.client
import socket
import threading
import time
from collections.abc import Callable

import pytest
from conftest import NoteApi

from lesstests.running.journal import RunJournal, RunSettings
from lesstests.running.proxy import RecordingProxy
from lesstests.traffic.http_exchange import HttpResponse
from lesstests.traffic.recording import Outcome

CHUNKED, COOKIES = "Transfer-Encoding: chunked\n", "Set-Cookie: a\nSet-Cookie: b\n"
EXPECT = "Expect: 100-continue\nContent-Length: 2\n"
OK = "HTTP/1.1 200 OK\nContent-Length: 2\n\nok"


class ListeningProxy(RecordingProxy):
    """A proxy with a client that sends raw text while one test runs. In the text, one newline ends a line."""

    journal: RunJournal  # pyright: ignore[reportIncompatibleVariableOverride]

    def __init__(self, upstream: str) -> None:
        super().__init__(0, upstream, RunJournal(RunSettings([], upstream)))
        self.journal.start("test")
        self.test = self.journal.tests["test"]

    def open(self, line: str, rest: str = "\n") -> socket.socket:
        connection = socket.create_connection(("127.0.0.1", self.server_port), timeout=5)
        text = f"{line} HTTP/1.1\nHost: test\n{rest}"
        connection.sendall(text.replace("\n", "\r\n").encode("latin-1"))
        return connection

    def exchange(self, line: str, rest: str = "\n") -> str:
        """Send one request and read until the proxy closes the connection."""
        with self.open(line, "Connection: close\n" + rest) as connection, connection.makefile("rb") as answer:
            return answer.read().decode("latin-1").replace("\r\n", "\n")

    @staticmethod
    def wait(ready: Callable[[], object]) -> None:
        deadline = time.monotonic() + 5
        while not ready():
            assert time.monotonic() < deadline
            time.sleep(0.005)


@pytest.mark.parametrize(
    ("line", "rest", "arrived_line", "arrived_rest"),
    [
        ("GET /a?q=%20&r=[1]|{x}&s=%zz&&t", "\n", "GET /base/a?q=%20&r=[1]|{x}&s=%zz&&t", "\n"),
        ("GET /a?q=\xc3\xa9", "X: \xe9\n\n", "GET /base/a?q=%C3%A9", "X: \xe9\n\n"),
        ("GET http://test:1/a?b=http://c/d", "\n", "GET /base/a?b=http://c/d", "\n"),
        ("GET /a", "X: 1\nX: 2\n\n", "GET /base/a", "X: 1\nX: 2\n\n"),
        ("GET /a", "Accept-Encoding: gzip, br\n\n", "GET /base/a", "Accept-Encoding: gzip, identity\n\n"),
        ("POST /a", f"{CHUNKED}\n3\nabc\n2;x=1\nde\n0\nX: 1\n\n", "POST /base/a", "Content-Length: 5\n\nabcde"),
        ("POST /a", f"{EXPECT}\n\xff\x00", "POST /base/a", f"{EXPECT}\n\xff\x00"),
    ],
)
def test_the_api_gets_the_request_the_test_sent(
    api: NoteApi, line: str, rest: str, arrived_line: str, arrived_rest: str
) -> None:
    api.raw["/base/a"] = OK
    with ListeningProxy(f"{api.url}/base/") as proxy:
        assert proxy.exchange(line, rest).endswith(OK)
    assert api.seen == [f"{arrived_line} HTTP/1.1\nHost: test\n{arrived_rest}"]
    request = proxy.test.exchanges[0].request
    assert request.target == arrived_line.partition("/base")[2]
    assert request.body == arrived_rest.rpartition("\n")[2].encode("latin-1")


@pytest.mark.parametrize(
    ("method", "answer", "received"),
    [
        ("GET", f"HTTP/1.1 200 \n{CHUNKED}{COOKIES}\n2\nok\n0\n\n", f"HTTP/1.1 200 \n{COOKIES}Content-Length: 2\n\nok"),
        ("GET", "HTTP/1.0 200 \xe9\n\nok", "HTTP/1.1 200 \xe9\nContent-Length: 2\n\nok"),
        ("GET", f"HTTP/1.1 100 Continue\n\n{OK}", OK),
        ("HEAD", "HTTP/1.1 200 OK\nContent-Length: 12\n\n", "HTTP/1.1 200 OK\nContent-Length: 12\n\n"),
        ("DELETE", "HTTP/1.1 204 No Content\nX: 1\n\n", "HTTP/1.1 204 No Content\nX: 1\n\n"),
        ("GET", "HTTP/1.1 304 \nContent-Length: 9\n\n", "HTTP/1.1 304 \nContent-Length: 9\n\n"),
    ],
)
def test_the_test_gets_the_answer_the_api_sent(api: NoteApi, method: str, answer: str, received: str) -> None:
    api.raw["/a"] = answer
    with ListeningProxy(api.url) as proxy:
        assert proxy.exchange(f"{method} /a") == received
    assert [exchange.response.body.decode() for exchange in proxy.test.exchanges] == [received.partition("\n\n")[2]]


@pytest.mark.parametrize(
    ("answer", "header", "error"),
    [
        ("HTTP/1.1 200 OK\nContent-Length: 20\n\nabc", "", "IncompleteRead"),
        ("", "", "RemoteDisconnected"),
        ("refused", "", "ConnectionRefusedError"),
        (OK, "Upgrade: websocket\n", "WebSocket"),
    ],
)
def test_a_request_without_a_full_answer_is_an_error(api: NoteApi, answer: str, header: str, error: str) -> None:
    api.raw["/a"] = answer
    with ListeningProxy("127.0.0.1:1" if answer == "refused" else api.url) as proxy:
        received = proxy.exchange("GET /a?key=secret", f"{header}\n")
    assert received.startswith("HTTP/1.1 502 ") and error in received
    assert not proxy.test.exchanges
    assert [text.partition(": ")[0] for text in proxy.test.errors] == ["GET /a"] and error in proxy.test.errors[0]


def test_the_answer_to_a_refused_upload_reaches_the_test() -> None:
    def refuse() -> None:
        connection = api.accept()[0]
        connection.recv(1000)
        connection.sendall(b"HTTP/1.1 413 Too Large\r\nContent-Length: 3\r\n\r\nbig")
        connection.close()

    with socket.create_server(("127.0.0.1", 0)) as api:
        threading.Thread(target=refuse, daemon=True).start()
        with ListeningProxy(f"127.0.0.1:{api.getsockname()[1]}") as proxy:
            answer = proxy.exchange("POST /a", f"Content-Length: 20000000\n\n{'a' * 20_000_000}")
    assert answer.startswith("HTTP/1.1 413 ") and not proxy.test.errors


def test_many_requests_on_one_connection_to_an_ipv6_api_are_fast() -> None:
    with NoteApi("::1") as api, ListeningProxy(f"http://[::1]:{api.server_port}") as proxy:
        connection = http.client.HTTPConnection("127.0.0.1", proxy.server_port)
        started = time.monotonic()
        for _ in range(50):
            connection.request("GET", "/notes")
            assert connection.getresponse().read() == b'{"notes": []}'

        # With Nagle's algorithm on, every answer waits 40 ms, which makes 2 seconds.
        assert time.monotonic() - started < 1
        connection.close()
    assert len(proxy.test.exchanges) == 50


def test_an_endless_event_stream_reaches_the_test_live(api: NoteApi) -> None:
    with ListeningProxy(api.url) as proxy:
        with proxy.open("GET /events") as connection, connection.makefile("rb") as answer:
            assert [answer.readline() for _ in range(6)][4:] == [b"data: tick\r\n", b"\r\n"]

        # The proxy notices on its next write that the test left.
        proxy.wait(lambda: not proxy.waiting)
    assert proxy.test.exchanges[0].response.body.startswith(b"data: tick\r\n\r\n")


def test_a_late_answer_belongs_to_the_test_that_asked(api: NoteApi) -> None:
    with ListeningProxy(api.url) as proxy:
        proxy.open("POST /slow").close()
        proxy.wait(lambda: api.seen)
        proxy.journal.end("test", Outcome.PASSED)
        proxy.journal.start("next")
        api.release.set()
        proxy.wait(lambda: not proxy.waiting)
        proxy.exchange("GET /notes")
    targets = [[exchange.request.target for exchange in test.exchanges] for test in proxy.journal.tests.values()]
    assert targets == [["/slow"], ["/notes"]]


def test_a_changed_answer_goes_to_the_test_and_the_real_one_in_the_recording(api: NoteApi) -> None:
    with ListeningProxy(api.url) as proxy:
        proxy.change = lambda exchange: HttpResponse(500, "Broken", body=exchange.response.body[:3])
        assert proxy.exchange("GET /notes") == 'HTTP/1.1 500 Broken\nContent-Length: 3\n\n{"n'
    assert proxy.test.exchanges[0].response.status == 200
