"""A WebSocket that goes around the proxy must still keep its test."""

import json
import os
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.proxy import Address, RecordingProxy
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.watch import Watch

PLUGIN = Path(cli.__file__).parent / "suite/plugin"


def _mark(test: str, start: int, outcome: str = "passed", **more: Any) -> dict[str, Any]:
    return {"test": test, "start_ns": start, "end_ns": start + 8, "outcome": outcome, "source": "a" * 64, **more}


def _hash(target: str) -> str:
    return sha256(target.encode()).hexdigest()


def _write(folder: Path, marks: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    for name, lines in (("marks", marks), ("exchanges", rows)):
        (folder / f"{name}.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))


def _get(ns: int, target: str = "/items", status: int = 200, **more: Any) -> dict[str, Any]:
    return {"ns": ns, "method": "GET", "target": target, "status": status, **more}


def test_every_pick_keeps_a_test_whose_websocket_the_proxy_did_not_see(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    chat = [_hash("/chat?room=1")]
    marks = [
        _mark("rest", 10),
        _mark("both", 20, websockets=chat),
        _mark("only", 30, websockets=[_hash("")]),
        _mark("seen", 40, websockets=chat),
        _mark("refused", 50, websockets=chat),
        _mark("asked", 60, websockets=chat),
        _mark("failed", 70, "failed", websockets=chat),
        _mark("again", 80, websockets=chat),
        _mark("again", 90),
        _mark("last", 100, websockets_before=[*chat, _hash("/setup")]),
    ]
    rows = [_get(mark["start_ns"] + 1) for mark in marks if mark["test"] not in ("only", "failed")]
    rows += [
        _get(42, "/chat?room=1", 101),
        _get(52, "/chat?room=1", 403, websocket=True),
        # The same address without an upgrade is another request.
        _get(62, "/chat?room=1", 403),
        _get(9, "/setup", 101),
    ]
    _write(tmp_path, marks, rows)
    cli.main(["join", "--run", str(tmp_path)])
    output = capsys.readouterr().out
    assert "3 passing tests opened a WebSocket that went around the proxy, such as 'both'" in output
    assert "1 WebSocket opened outside every test went around the proxy" in output
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert suite.unseen_websockets == {"both": 1, "only": 1, "asked": 1}

    layout, out = str(tmp_path / "suite.jsonl"), tmp_path / "pick"
    cli.main(["reduce", "--recording", layout, "--out", str(out), "--report", "--budgets", "cover", "60"])
    notice = "3 tests opened a WebSocket that went around the proxy. They are always kept."
    assert notice in capsys.readouterr().out
    assert notice in (out / "report.md").read_text()
    for budget in ("cover", "60"):
        assert {"both", "only", "asked", "seen"} <= set((out / f"{budget}.txt").read_text().splitlines())
    cli.main(["why", "both", "--recording", layout, "--pick", str(out)])
    assert "because it opened a WebSocket that went around the proxy" in capsys.readouterr().out

    plan = tmp_path / "day.json"
    cli.main(["daily", "--run", str(tmp_path), "--kept", str(out / "cover.txt"), "--out", str(plan)])
    assert json.loads(plan.read_text())["dropped"].keys() <= {"rest", "refused", "again", "last"}


def test_daily_refuses_a_kept_list_without_the_test(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(tmp_path, [_mark("rest", 10), _mark("both", 20, websockets=[_hash("/chat")])], [_get(11), _get(21)])
    cli.main(["join", "--run", str(tmp_path)])
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path / "pick")])
    kept = tmp_path / "pick/mine.txt"
    kept.write_text("rest\n")
    with pytest.raises(SystemExit):
        cli.main(["daily", "--run", str(tmp_path), "--kept", str(kept), "--out", str(tmp_path / "day.json")])
    assert "Give --kept a full pick" in capsys.readouterr().err


def test_old_files_read_as_before_and_older_versions_stop(tmp_path: Path) -> None:
    _write(tmp_path, [_mark("case", 10)], [_get(11, "/chat", 101)])
    cli.main(["join", "--run", str(tmp_path)])
    assert SuiteRecording.load(tmp_path / "suite.jsonl").head.keys() == {"tests", "outcomes", "unowned"}

    path = tmp_path / "new.jsonl"
    SuiteRecording(
        ["case"], {"case": "passed"}, [Call("case", "GET", "/", 200)], 2, unseen_websockets={"case": 1}
    ).save(path)
    with pytest.raises(ValueError, match="Update lesstests to read unseen_websockets"):
        int(json.loads(path.read_text().splitlines()[0])["unowned"])
    assert SuiteRecording.load(path).unowned == 2


@pytest.mark.parametrize("bad", [[], {"other": 1}, {"case": 0}, {"case": True}, {"failed": 1}])
def test_bad_counts_are_refused(tmp_path: Path, bad: object) -> None:
    path = tmp_path / "suite.jsonl"
    head = {"tests": ["case", "failed"], "outcomes": {"case": "passed", "failed": "failed"}, "unseen_websockets": bad}
    path.write_text(json.dumps(head) + "\n")
    with pytest.raises(ValueError, match="unseen_websockets"):
        SuiteRecording.load(path)


def test_watch_tells_a_refused_websocket_from_a_normal_request(tmp_path: Path) -> None:
    with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", 9), tmp_path / "run") as watch:
        for header in (Headers((("Upgrade", "WebSocket"),)), Headers()):
            watch._proxy.log.add(
                Exchange(HttpRequest("GET", "/chat", header, Body()), HttpResponse(403, "", Headers(), Body()))
            )
    assert isinstance(watch._proxy, RecordingProxy)
    rows = [json.loads(line) for line in (tmp_path / "run/exchanges.jsonl").read_text().splitlines()]
    assert [row.get("websocket") for row in rows] == [True, None]


CLIENTS = {
    "tornado/websocket.py": """
class WebSocketClientConnection:
    def __init__(self, request): pass

def websocket_connect(url):
    from types import SimpleNamespace
    return WebSocketClientConnection(SimpleNamespace(url=url))
""",
    "aiohttp/client.py": """
class Url(str):
    def extend_query(self, params): return Url(f"{self}?{params}")

class ClientSession:
    def _build_url(self, url): return Url("http://127.0.0.1:1" + url)
    def ws_connect(self, url, **options): return self._ws_connect(url, **options)
    async def _ws_connect(self, url, *, params=None): raise OSError("refused")
""",
    "websockets/client.py": """
class ClientProtocol:
    def __init__(self, uri): pass
""",
    "websockets/legacy/client.py": """
class WebSocketClientProtocol:
    async def handshake(self, wsuri): pass
""",
}


def test_the_marks_plugin_notes_each_client_in_the_test_that_opens_it(tmp_path: Path) -> None:
    for name, text in CLIENTS.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        for folder in list(path.relative_to(tmp_path).parents)[:-1]:
            (tmp_path / folder / "__init__.py").touch()
    (tmp_path / "conftest.py").write_text("""
import pytest
from tornado.websocket import websocket_connect
websocket_connect("ws://127.0.0.1:1/never-noted-before-the-plugin-starts")

def pytest_collection_modifyitems(): websocket_connect("ws://127.0.0.1:1/setup")

@pytest.fixture
def chat(): return websocket_connect("ws://127.0.0.1:1")
""")
    (tmp_path / "test_app.py").write_text("""
import asyncio
from types import SimpleNamespace
import pytest

def test_rest(): pass

def test_tornado(chat): pass

def test_aiohttp():
    from aiohttp.client import ClientSession
    with pytest.raises(OSError):
        asyncio.run(ClientSession().ws_connect("/chat", params="a=1"))

def test_websockets():
    from websockets.client import ClientProtocol
    from websockets.legacy.client import WebSocketClientProtocol
    ClientProtocol(SimpleNamespace(resource_name="/new"))
    asyncio.run(WebSocketClientProtocol().handshake(SimpleNamespace(resource_name="/old")))
    ClientProtocol(None)
""")
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join([str(PLUGIN), str(tmp_path)])}
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "lesstests_marks"]
    result = subprocess.run(
        [*command, "--lesstests-marks", "marks.jsonl"], cwd=tmp_path, env=environment, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [json.loads(line) for line in (tmp_path / "marks.jsonl").read_text().splitlines()]
    assert [row.get("websockets") for row in rows] == [
        None,
        [_hash("/")],
        [_hash("/chat?a=1")],
        [_hash("/new"), _hash("/old"), _hash("")],
    ]
    assert [row.get("websockets_before") for row in rows] == [[_hash("/setup")], None, None, None]
