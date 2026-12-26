import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording


@pytest.fixture
def path(tmp_path: Path) -> Path:
    tests = ["chat", "news", "pets", "same", "bad"]
    calls = [
        Call("chat", "GET", "/socket", 101),
        Call("chat", "GET", "/socket", 101),
        Call("news", "GET", "/socket", 101),
        Call("pets", "GET", "/pets", 200),
        Call("same", "GET", "/pets", 200),
        Call("bad", "GET", "/socket", 101),
    ]
    outcomes = {**dict.fromkeys(tests, "passed"), "bad": "failed"}
    SuiteRecording(tests, outcomes, calls).save(tmp_path / "suite.jsonl")
    return tmp_path / "suite.jsonl"


def test_every_pick_keeps_the_tests_that_open_a_websocket(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: The messages are not in the recording, so two such tests that look equal both stay."""
    out = path.parent / "pick"
    args = ["reduce", "--recording", str(path), "--out", str(out), "--report", "--budgets"]
    cli.main([*args, "cover", "50"])
    assert (out / "cover.txt").read_text().splitlines()[:2] == ["chat", "news"]
    assert len((out / "cover.txt").read_text().splitlines()) == 3
    assert (out / "50.txt").read_text().splitlines() == ["chat", "news"]
    message = "3 calls opened a WebSocket"
    assert message in capsys.readouterr().out
    assert message in (out / "report.md").read_text()
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["websockets"] == 3
    assert "incomplete_uploads" not in summary
    cli.main(["why", "news", "--recording", str(path), "--pick", str(out)])
    assert "because it opened a WebSocket" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main([*args, "25"])
    assert "WebSocket" in capsys.readouterr().err


def test_looks_refuses_a_recording_with_a_websocket(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = path.parent / "out"
    with pytest.raises(SystemExit):
        cli.main(["looks", "--recording", str(path), "--out", str(out), "--run", "unused {tests} {report}"])
    assert "cannot replay a WebSocket" in capsys.readouterr().err
    assert not out.exists()
