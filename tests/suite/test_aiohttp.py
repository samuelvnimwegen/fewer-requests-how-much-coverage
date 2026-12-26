import os
import subprocess
import sys
from pathlib import Path

from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.watch import Watch


def test_only_aiohttp_test_servers_are_recorded_and_streams_are_unchanged(tmp_path: Path) -> None:
    package = tmp_path / "aiohttp"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "streams.py").write_text("""
class StreamReader:
    def __init__(self):
        self._buffer = [b"already "]
    def is_eof(self):
        return False
    def feed_data(self, data, size=0):
        self._buffer.append(data)
        return True
""")
    (package / "web_protocol.py").write_text("""
class RequestHandler:
    def __init__(self, server):
        self._manager = server

    async def _handle_request(self, request, start, handler):
        return await handler(request), False
""")
    (package / "test_utils.py").write_text("""
from types import SimpleNamespace
class Server: pass
class BaseTestServer:
    async def start_server(self):
        self.runner = SimpleNamespace(server=Server())
""")
    (tmp_path / "test_app.py").write_text("""
import asyncio
from types import SimpleNamespace
from aiohttp.test_utils import BaseTestServer, Server
from aiohttp.web_protocol import RequestHandler
from aiohttp.streams import StreamReader

async def run():
    server = BaseTestServer()
    await server.start_server()
    async def request(manager, path, headers):
        observed = []
        async def original(data):
            observed.append(data)
        writer = SimpleNamespace(_on_chunk_sent=original, length=None)
        req = SimpleNamespace(method="POST", raw_path=path, headers=headers, content=StreamReader(), writer=writer)
        async def handler(request):
            assert request is req
            await asyncio.sleep(0)
            assert request.content.feed_data(path.encode(), 5)
            assert request.content._buffer == [b"already ", path.encode()]
            if path == "/sendfile":
                return SimpleNamespace(status=201, content_length=4)
            for chunk in [b"first", b"second"]:
                await request.writer._on_chunk_sent(chunk)
            return SimpleNamespace(status=101 if path == "/ws" else 201)
        answer, reset = await RequestHandler(manager)._handle_request(req, 0, handler)
        assert answer.status == (101 if path == "/ws" else 201) and not reset
        assert observed == ([] if path == "/sendfile" else [b"first", b"second"])
        assert writer._on_chunk_sent is original
    await asyncio.gather(request(server.runner.server, "/x?a=1", {}),
                         request(server.runner.server, "/y", {}),
                         request(server.runner.server, "/sendfile", {}),
                         request(Server(), "/external", {}),
                         request(server.runner.server, "/ws", {"Upgrade":"websocket"}))

def test_requests(): asyncio.run(run())
""")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl"],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(Watch.plugin_folder())},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert suite.calls == [
        Call("test_app.py::test_requests", "POST", path, 201, b"already " + path.encode(), b"firstsecond")
        for path in ["/x?a=1", "/y"]
    ] + [
        Call("test_app.py::test_requests", "POST", "/sendfile", 201, b"already /sendfile"),
        Call("test_app.py::test_requests", "POST", "/ws", 101),
    ]
    assert "1 streams not read to the end" in result.stdout
