import json
from pathlib import Path

import pytest

from lesstests.record.compare import LiveComparison


def record(folder: Path, text: str, target: str = "/") -> Path:
    folder.mkdir()
    (folder / "tests").mkdir()
    request = {"method": "GET", "target": target}
    response = {"status": 200, "body": {"text": text}}
    row = {"test": "demo.case", "outcome": "passed", "exchanges": [{"request": request, "response": response}]}
    (folder / "tests/demo.case.json").write_text(json.dumps(row))
    return folder


def test_only_control_variable_fields_can_change(tmp_path: Path):
    a = record(tmp_path / "a", '{"stamp":1,"id":2}')
    b = record(tmp_path / "b", '{"stamp":2,"id":2}')
    live = record(tmp_path / "live", '{"stamp":3,"id":3}')
    result = LiveComparison.compare(a, b, live, {"demo.case"}, a)[0]
    assert result["unstable"] and result["mask_count"] == 1
    assert result["checks"]["first"] == dict(outcome=True, sequence=True, body=False, site=True)
    assert all(LiveComparison.compare(a, b, a, {"demo.case"}, a)[0]["checks"]["second"].values())


def test_pick_rejects_duplicate_and_unknown_identifiers(tmp_path: Path):
    pick = tmp_path / "pick"
    pick.write_text("demo.case\ndemo.case\n")
    with pytest.raises(ValueError, match="Invalid pick"):
        LiveComparison.names(pick)
    a = record(tmp_path / "a", "OK")
    with pytest.raises(ValueError, match="identifiers differ"):
        LiveComparison.compare(a, a, a, {"extra"}, a)


def test_failure_identity_and_changing_values():
    def site(message):
        return "AssertionError", message, "test(Demo.java:12)"

    a = site("expected 10 but got 12")
    b = site("expected 10 but got 13")
    assert LiveComparison.same_site(a, b, a, site("expected 10 but got 14"))
    assert not LiveComparison.same_site(a, b, a, site("expected 11 but got 14"))
    assert not LiveComparison.same_site(a, b, a, site("expected 10 failures, got 14"))
    assert LiveComparison.same_site(a, b, a, None) is None


def test_execution_clock_reprepares_before_workload(tmp_path: Path, monkeypatch):
    from io import BytesIO

    from lesstests.record import recording

    calls = []

    class Service:
        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")

    class Warmup(BytesIO):
        status = 200

    def warm(*args, **kwargs):
        calls.append("warm")
        return Warmup()

    loads = iter([(0.0, 0, 0), (1.2, 0, 0), (0.0, 0, 0), (0.5, 0, 0)])
    monkeypatch.setattr(recording.os, "getloadavg", lambda: next(loads))
    monkeypatch.setattr(recording.urllib.request, "urlopen", warm)
    p = tmp_path / "clock.json"
    recording.ExecutionClock("http://127.0.0.1/", p).measure(Service(), lambda: calls.append("workload"))
    assert calls == ["start", "warm", "stop", "start", "warm", "workload", "stop"]
    assert json.loads(p.read_text())["load"] == 0.5
