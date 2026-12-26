from pathlib import Path

import pytest

from lesstests.suite.layout import SuiteRecording
from tests.suite.test_inprocess import HTTPX, _pytest


@pytest.mark.parametrize("workers", [0, 2])
@pytest.mark.parametrize("plugin", ["lesstests_marks", "lesstests.suite.plugin"])
def test_import_time_login_is_outside_all_tests(tmp_path: Path, plugin: str, workers: int) -> None:
    """Count the controller and worker logins without giving their items to the first test."""
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "conftest.py").write_text("""
from types import SimpleNamespace
import httpx
import pytest

def send(target):
    url = SimpleNamespace(scheme="http", raw_path=target)
    request = SimpleNamespace(method="GET", url=url, stream=SimpleNamespace(_stream=b"ok"))
    return httpx.WSGITransport().handle_request(request)

login = send(b"/login")

@pytest.fixture
def client():
    assert login.status_code == 202
    return send
""")
    (tmp_path / "test_api.py").write_text('def test_list(client): assert client(b"/pets").status_code == 202\n')
    result = _pytest(tmp_path, "-p", plugin, "--lesstests-in-process", "suite.jsonl", "-n", str(workers))
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert [(call.test, call.target) for call in suite.calls] == [("test_api.py::test_list", "/pets")]
    assert suite.unowned == 1 + workers
    assert f"1 requests, {1 + workers} outside tests, 0 unanswered" in result.stdout


def test_output_path_is_resolved_once_after_conftest(tmp_path: Path) -> None:
    """Open and finish the same recording even when conftest changes the working directory."""
    (tmp_path / "stage").mkdir()
    (tmp_path / "conftest.py").write_text('import os\nos.chdir("stage")\n')
    (tmp_path / "test_api.py").write_text("def test_list(): pass\n")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl", "test_api.py")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / "suite.jsonl").exists()
    assert SuiteRecording.load(tmp_path / "stage/suite.jsonl").outcomes == {"test_api.py::test_list": "passed"}
