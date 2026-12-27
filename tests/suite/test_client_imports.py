from pathlib import Path

import pytest

from lesstests.suite.layout import SuiteRecording
from tests.suite.test_inprocess import HTTPX, _pytest

REQUEST = """
from types import SimpleNamespace
import httpx

def send(target):
    url = SimpleNamespace(scheme="http", raw_path=target)
    request = SimpleNamespace(method="GET", url=url, stream=SimpleNamespace(_stream=b"ok"))
    return httpx.WSGITransport().handle_request(request)
"""
TEST = REQUEST + '\ndef test_list(): assert send(b"/pets").status_code == 202\n'


def test_conftest_can_choose_a_vendored_client(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX + "\nversion = 'installed'\n")
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    (vendor / "httpx.py").write_text(HTTPX + "\nversion = 'vendored'\n")
    (tmp_path / "conftest.py").write_text(
        'import sys\nsys.path.insert(0, "vendor")\n'
        + REQUEST
        + '\nassert httpx.version == "vendored"\nsend(b"/login")\n'
    )
    (tmp_path / "test_api.py").write_text(TEST)
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert suite.unowned == 1
    assert [call.target for call in suite.calls] == ["/pets"]


def test_unused_clients_stay_unloaded_even_after_httpx_import(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    for name in ("django", "werkzeug", "starlette", "httpx2", "webtest", "tornado", "ninja"):
        package = tmp_path / name
        package.mkdir()
        (package / "__init__.py").write_text('raise RuntimeError("suite has not configured this client")\n')
    (tmp_path / "test_api.py").write_text(TEST)
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call.target for call in SuiteRecording.load(tmp_path / "suite.jsonl").calls] == ["/pets"]


def test_client_added_to_sys_modules_by_conftest_is_recorded(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "vendored.py").write_text(HTTPX)
    (tmp_path / "conftest.py").write_text('import sys, vendored\nsys.modules["httpx"] = vendored\n')
    (tmp_path / "test_api.py").write_text(TEST)
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [call.target for call in SuiteRecording.load(tmp_path / "suite.jsonl").calls] == ["/pets"]


def test_pytest_rewritten_client_is_attached_before_conftest_uses_it(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "conftest.py").write_text(
        'import pytest\npytest.register_assert_rewrite("httpx")\n' + REQUEST + '\nsend(b"/login")\n'
    )
    (tmp_path / "test_api.py").write_text(TEST)
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert suite.unowned == 1
    assert [call.target for call in suite.calls] == ["/pets"]


def test_plugin_startup_does_not_import_clients(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    clients = ("aiohttp", "django", "httpx", "httpx2", "ninja", "starlette", "tornado", "webtest", "werkzeug")
    for name in clients:
        (tmp_path / f"{name}.py").touch()
    (tmp_path / "test_api.py").write_text(
        f"import sys\ndef test_startup(): assert not set({clients!r}).intersection(sys.modules)\n"
    )
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
