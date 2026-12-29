"""A real API on this machine, and real pytest suites that call it through the proxy."""

import json
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest

from lesstests.recording import SuiteRecording
from lesstests.recording_proxy import LocalServer
from lesstests.suite_run import RunSettings, SuiteRunner


class NoteApi(LocalServer):
    """Keeps notes in memory. `raw` holds paths that answer with exact bytes, and `seen` every request."""

    def __init__(self) -> None:
        self.notes: list[Any] = []
        self.raw: dict[str, bytes] = {}
        self.seen: list[tuple[str, list[tuple[str, str]], bytes]] = []
        self.release = threading.Event()
        super().__init__(("127.0.0.1", 0), NoteHandler)


class NoteHandler(BaseHTTPRequestHandler):
    server: NoteApi  # pyright: ignore[reportIncompatibleVariableOverride]
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def _serve(self) -> None:
        api, path = self.server, self.path.partition("?")[0]
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        api.seen.append((self.requestline, self.headers.items(), body))
        if path in api.raw:
            self.wfile.write(api.raw[path])
            self.close_connection = True
        elif path == "/events":
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n")
            while not api.release.wait(0.01):
                self.wfile.write(b"data: tick\n\n")
        else:
            if path == "/slow":
                api.release.wait(5)
            if self.command == "POST":
                api.notes.append(json.loads(body) if body else None)
            elif self.command == "DELETE":
                api.notes.clear()
            answer = json.dumps({"notes": api.notes}).encode()
            self.send_response(201 if self.command == "POST" else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

    do_GET = do_POST = do_DELETE = do_HEAD = _serve

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def api() -> Iterator[NoteApi]:
    with NoteApi() as server:
        yield server
        server.release.set()


class SuiteFolder:
    """Writes a pytest suite and runs it for real."""

    PRELUDE = """
import json, os, time, urllib.request
import pytest

def call(method, path="/notes", body=None, timeout=5):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(os.environ["LESSTESTS_PROXY"] + path, data, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.load(answer)["notes"]
"""

    def __init__(self, folder: Path, upstream: str) -> None:
        self.folder = folder
        self.settings = RunSettings([sys.executable, "-m", "pytest", "-q", f"--rootdir={folder}", str(folder)], upstream)
        self.settings.command += ["-p", "no:cacheprovider"]

    def write(self, code: str, name: str = "test_notes.py") -> None:
        (self.folder / name).write_text(self.PRELUDE + code, encoding="utf-8")

    def run(self, *arguments: str, **choices: Any) -> SuiteRecording:
        self.settings.command += arguments
        return SuiteRunner(self.settings).run(**choices)


@pytest.fixture
def suite(tmp_path: Path, api: NoteApi) -> SuiteFolder:
    return SuiteFolder(tmp_path, api.url)
