from pathlib import Path

from lesstests.suite.layout import Call, SuiteRecording
from tests.suite.test_inprocess import HTTPX, _pytest


def test_tornado_records_only_local_dispatches_including_redirects_and_fixture_calls(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    package = tmp_path / "tornado"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "httpserver.py").write_text("""
class HTTPServer:
    def add_sockets(self, sockets):
        self._sockets = dict(enumerate(sockets))
""")
    (package / "simple_httpclient.py").write_text("""
class _HTTPConnection:
    def __init__(self, request, client=True):
        self.request = request
        self.client = client

    async def run(self):
        if self.request.url.endswith("closed"):
            raise ConnectionError
        if self.request.body_producer:
            sent = []
            await self.request.body_producer(sent.append)
            assert sent == [b"one", b"two"]
        self.code = self.request.status
        for part in (b"first", b"last"):
            pending = self.data_received(part)
            if pending is not None:
                await pending
        self.finish()
        if self.code == 302:
            await _HTTPConnection(self.request.redirect).run()
        if self.code == 404:
            raise LookupError("missing")

    def data_received(self, chunk):
        if self.request.streaming_callback:
            return self.request.streaming_callback(chunk)

    def finish(self):
        pass
""")
    (tmp_path / "test_app.py").write_text("""
import asyncio
import httpx
from types import SimpleNamespace
import pytest
from tornado.httpserver import HTTPServer
from tornado.simple_httpclient import _HTTPConnection

class Socket:
    def getsockname(self):
        return ("127.0.0.1", 8765)

def request(path, status=200, method="GET", body=None, host="127.0.0.1:8765"):
    return SimpleNamespace(url="http://" + host + path, method=method, status=status,
                           body=body, streaming_callback=None, body_producer=None)

@pytest.fixture
def server():
    app = HTTPServer()
    other = Socket()
    other.getsockname = lambda: ("127.0.0.2", 8767)
    app.add_sockets(iter([Socket(), other]))
    asyncio.run(_HTTPConnection(request("/setup")).run())
    yield app
    asyncio.run(_HTTPConnection(request("/cleanup")).run())

def test_client(server):
    req = request("/send%2Fa?q=x+y#unused", 302, "POST", b"data")
    req.redirect = request("/here")
    asyncio.run(_HTTPConnection(req).run())
    with pytest.raises(LookupError):
        asyncio.run(_HTTPConnection(request("/error", 404)).run())
    with pytest.raises(ConnectionError):
        asyncio.run(_HTTPConnection(request("/closed")).run())
    parts = []
    async def receive(part):
        parts.append(part)
    async def upload(write):
        write(b"one")
        write(b"two")
    stream = request("?a=b", 201, "PUT")
    stream.streaming_callback = receive
    stream.body_producer = upload
    asyncio.run(_HTTPConnection(stream).run())
    assert parts == [b"first", b"last"]
    assert stream.streaming_callback is receive and stream.body_producer is upload
    asyncio.run(_HTTPConnection(request("/external", host="other.example:8765")).run())
    asyncio.run(_HTTPConnection(request("/other", host="localhost:8766")).run())
    asyncio.run(_HTTPConnection(request("/other", host="[::1]:8765")).run())
    asyncio.run(_HTTPConnection(request("/different-server", host="localhost:8767")).run())
    asyncio.run(_HTTPConnection(request("/websocket"), client=None).run())
    req = SimpleNamespace(method="GET", url=SimpleNamespace(scheme="http", raw_path=b"/wsgi"),
                          stream=SimpleNamespace(_stream=b"ok"))
    assert httpx.WSGITransport().handle_request(req).status_code == 202
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    owner = "test_app.py::test_client"
    assert suite.calls == [
        Call(owner, "GET", "/setup", 200, b"", b"firstlast"),
        Call(owner, "POST", "/send%2Fa?q=x+y", 302, b"data", b"firstlast"),
        Call(owner, "GET", "/here", 200, b"", b"firstlast"),
        Call(owner, "GET", "/error", 404, b"", b"firstlast"),
        Call(owner, "GET", "/closed", None),
        Call(owner, "PUT", "/?a=b", 201, b"onetwo", b"firstlast"),
        Call(owner, "GET", "/websocket", 200, b"", b"firstlast"),
        Call(owner, "GET", "/wsgi", 202, b"", b"ok"),
        Call(owner, "GET", "/cleanup", 200, b"", b"firstlast"),
    ]
    assert "1 unanswered" in result.stdout
