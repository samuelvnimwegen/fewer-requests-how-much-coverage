import os
import subprocess
import sys
from pathlib import Path

from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.watch import Watch


def _run(folder: Path, source: str) -> str:
    (folder / "test_app.py").write_text(source)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl"],
        cwd=folder,
        env={**os.environ, "PYTHONPATH": str(Watch.plugin_folder())},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_direct_view_calls_use_the_prepared_ninja_request_and_response(tmp_path: Path) -> None:
    package = tmp_path / "ninja/testing"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "client.py").write_text("""
class TestClient:
    def _call(self, func, request, kwargs):
        return func(request, **kwargs)

class TestAsyncClient:
    async def _call(self, func, request, kwargs):
        return await func(request, **kwargs)
""")
    summary = _run(
        tmp_path,
        """
import asyncio
import pytest
from types import SimpleNamespace
def test_calls():
    from ninja.testing.client import TestClient, TestAsyncClient
    client = TestClient()
    query = SimpleNamespace(urlencode=lambda: "x=1&x=2")
    req = SimpleNamespace(method="POST", path="/add", GET=query, body='{"name":"café"}', POST={})
    answer = SimpleNamespace(status_code=201, content=b"result", streaming=True)
    def create(request, item):
        assert request is req and item == 1
        return answer
    assert client._call(create, req, {"item": 1}) is answer
    req.method, req.path, req.body = "PUT", "/edit?x=%2f", b"raw"
    async def update(request):
        return answer
    assert asyncio.run(TestAsyncClient()._call(update, req, {})) is answer
    req.method, req.path, req.body, req.POST, req.GET = "PATCH", "edit", b"", query, {}
    assert client._call(create, req, {"item": 1}) is answer
    def fail(request):
        raise ValueError("boom")
    with pytest.raises(ValueError, match="boom"):
        client._call(fail, req, {})
""",
    )
    test = "test_app.py::test_calls"
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == [
        Call(test, "POST", "/add?x=1&x=2", 201, '{"name":"café"}'.encode(), b"result"),
        Call(test, "PUT", "/edit?x=%2f", 201, b"raw", b"result"),
        Call(test, "PATCH", "/edit", 201, b"x=1&x=2", b"result"),
        Call(test, "PATCH", "/edit", None, b"x=1&x=2"),
    ]
    assert "1 unanswered" in summary


def test_an_unknown_client_explains_why_the_recording_is_empty(tmp_path: Path) -> None:
    package = tmp_path / "ninja"
    package.mkdir()
    (package / "__init__.py").write_text('raise RuntimeError("Django is not configured")')
    summary = _run(tmp_path, "def test_something(): pass")
    assert "No HTTP requests recorded" in summary
    assert "unsupported" in summary and "watch" in summary
    assert SuiteRecording.load(tmp_path / "suite.jsonl").outcomes == {"test_app.py::test_something": "passed"}
