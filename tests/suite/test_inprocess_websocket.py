from pathlib import Path

from lesstests.suite.layout import Call, SuiteRecording
from tests.suite.test_inprocess import HTTPX, _pytest


def _calls(folder: Path) -> list[Call]:
    result = _pytest(folder, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    return SuiteRecording.load(folder / "suite.jsonl").calls


def test_starlette_records_the_answer_to_a_websocket_request(tmp_path: Path) -> None:
    """Requirement: The ASGI rules say that a close before the accept is a 403."""
    (tmp_path / "httpx.py").write_text(HTTPX)
    package = tmp_path / "starlette"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "testclient.py").write_text("""
import httpx

class WebSocketDisconnect(Exception):
    code = 1000

class Denial(WebSocketDisconnect):
    status_code, content = 401, b"no"

class _TestClientTransport:
    def handle_request(self, request): pass

class WebSocketTestSession:
    def __init__(self, scope, error=None):
        self.app, self.scope, self.error = None, scope, error

    def __enter__(self):
        if self.error:
            raise self.error
        return self

    def __exit__(self, *args): pass
""")
    (tmp_path / "test_app.py").write_text("""
import pytest
from starlette.testclient import Denial, WebSocketDisconnect, WebSocketTestSession

def test_chat():
    with WebSocketTestSession({"raw_path": b"/a%20b", "query_string": b"x=1"}) as session:
        assert isinstance(session, WebSocketTestSession)
    for error in [WebSocketDisconnect(), Denial(), ValueError()]:
        with pytest.raises(type(error)):
            WebSocketTestSession({"raw_path": b"/no", "query_string": b""}, error).__enter__()
""")
    owner = "test_app.py::test_chat"
    assert _calls(tmp_path) == [
        Call(owner, "GET", "/a%20b?x=1", 101),
        Call(owner, "GET", "/no", 403),
        Call(owner, "GET", "/no", 401, b"", b"no"),
        Call(owner, "GET", "/no", None),
    ]


def test_tornado_records_the_start_of_a_websocket(tmp_path: Path) -> None:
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
    client = None

    def __init__(self, request):
        self.request = request

    async def run(self):
        await self.headers_received(self.request.line, {})
        if self.code != 101:
            self.data_received(b"no")
            self.finish()

    async def headers_received(self, start_line, headers):
        self.code = start_line.code

    def data_received(self, chunk): pass

    def finish(self): pass
""")
    (tmp_path / "test_app.py").write_text("""
import asyncio
from types import SimpleNamespace
from tornado.httpserver import HTTPServer
from tornado.simple_httpclient import _HTTPConnection

class Socket:
    def getsockname(self):
        return "127.0.0.1", 8765

def test_chat():
    server = HTTPServer()
    server.add_sockets([Socket()])
    for path, code in [("/chat?x=1", 101), ("/no", 403)]:
        request = SimpleNamespace(url="http://127.0.0.1:8765" + path, method="GET", body=None,
                                  body_producer=None, line=SimpleNamespace(code=code))
        asyncio.run(_HTTPConnection(request).run())
""")
    owner = "test_app.py::test_chat"
    assert _calls(tmp_path) == [Call(owner, "GET", "/chat?x=1", 101), Call(owner, "GET", "/no", 403, b"", b"no")]


def test_channels_records_the_answer_to_a_websocket_request(tmp_path: Path) -> None:
    package = tmp_path / "channels" / "testing"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "websocket.py").write_text("""
class WebsocketCommunicator:
    def __init__(self, path, query, answer):
        self.scope, self.answer = {"path": path, "query_string": query}, answer

    async def connect(self, timeout=1):
        if self.answer is None:
            raise TimeoutError
        return self.answer, timeout
""")
    (tmp_path / "test_app.py").write_text("""
import asyncio
import pytest
from channels.testing.websocket import WebsocketCommunicator

def test_chat():
    assert asyncio.run(WebsocketCommunicator("/a b", b"x=1", True).connect(timeout=2)) == (True, 2)
    assert asyncio.run(WebsocketCommunicator("/no", b"", False).connect()) == (False, 1)
    with pytest.raises(TimeoutError):
        asyncio.run(WebsocketCommunicator("/slow", b"", None).connect())
""")
    owner = "test_app.py::test_chat"
    assert _calls(tmp_path) == [
        Call(owner, "GET", "/a%20b?x=1", 101),
        Call(owner, "GET", "/no", 403),
        Call(owner, "GET", "/slow", None),
    ]
