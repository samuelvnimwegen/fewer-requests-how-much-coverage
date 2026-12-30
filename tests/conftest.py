"""A real API on this machine, and real pytest suites that call it through the proxy."""

import json
import socket
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest

from lesstests.running.journal import RunSettings
from lesstests.running.proxy import LocalServer
from lesstests.running.suite_runner import SuiteRunner
from lesstests.traffic.recording import SuiteRecording


class NoteApi(LocalServer):
    """Keeps notes in memory. `raw` holds paths with an exact answer. In `raw` and `seen` one newline ends a line."""

    def __init__(self, host: str = "127.0.0.1") -> None:
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self.notes: list[Any] = []
        self.raw: dict[str, str] = {}
        self.seen: list[str] = []
        self.release = threading.Event()
        super().__init__((host, 0), NoteHandler)


class NoteHandler(BaseHTTPRequestHandler):
    server: NoteApi  # pyright: ignore[reportIncompatibleVariableOverride]
    protocol_version = "HTTP/1.1"

    def _serve(self) -> None:
        api, path = self.server, self.path.partition("?")[0]
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("latin-1")
        head = [self.requestline, *(f"{name}: {value}" for name, value in self.headers.items())]
        api.seen.append("\n".join([*head, "", body]))
        if path in api.raw:
            self.close_connection = True
            return self._write(api.raw[path])
        if path == "/events":
            self._write("HTTP/1.1 200 OK\nContent-Type: text/event-stream\n\n")
            while not api.release.wait(0.01):
                self._write("data: tick\n\n")
        if path == "/slow":
            api.release.wait(5)
        if self.command == "POST":
            api.notes.append(json.loads(body or "null"))
        elif self.command == "DELETE":
            api.notes.clear()
        answer = json.dumps({"notes": api.notes})
        self._write(f"HTTP/1.1 200 OK\nContent-Type: application/json\nContent-Length: {len(answer)}\n\n{answer}")

    do_GET = do_POST = do_DELETE = do_HEAD = _serve  # noqa: N815

    def _write(self, text: str) -> None:
        self.wfile.write(text.replace("\n", "\r\n").encode("latin-1"))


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
    url = os.environ["LESSTESTS_PROXY"] + path
    request = urllib.request.Request(url, json.dumps(body).encode() if body else None, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.load(answer)["notes"]
"""

    def __init__(self, folder: Path, upstream: str) -> None:
        self.folder = folder
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--rootdir={folder}", str(folder)]
        self.settings = RunSettings(command, upstream)

    def write(self, code: str) -> None:
        (self.folder / "test_notes.py").write_text(self.PRELUDE + code, encoding="utf-8")

    def run(self, *arguments: str, only: list[str] | None = None) -> SuiteRecording:
        self.settings.command += arguments
        return SuiteRunner(self.settings).run(only)

    @staticmethod
    def clear(url: str) -> str:
        """The shell command that deletes all notes."""
        return f'{sys.executable} -c \'from urllib.request import *; urlopen(Request("{url}", method="DELETE"))\''


@pytest.fixture
def suite(tmp_path: Path, api: NoteApi) -> SuiteFolder:
    return SuiteFolder(tmp_path, api.url)
