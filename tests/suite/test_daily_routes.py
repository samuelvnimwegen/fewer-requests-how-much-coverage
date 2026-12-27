import hashlib
import json
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.suite.daily import DailyItems, DailyPick


@pytest.fixture
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    with Path("marks.jsonl").open("w") as marks, Path("exchanges.jsonl").open("w") as calls:
        for i, test in enumerate(["first", "second"], 1):
            mark = {"test": test, "start_ns": i, "end_ns": i, "outcome": "passed", "source": "a" * 64}
            print(json.dumps(mark), file=marks)
            print(json.dumps({"ns": i, "method": "GET", "target": f"/v/{i}", "status": 200}), file=calls)
    main(["join", "--run", "."])
    Path("api.json").write_text(
        json.dumps({"swagger": "2.0", "basePath": "/wrong", "paths": {"/1": {"get": {}}, "/2": {"get": {}}}})
    )
    return Path("suite.jsonl")


def _daily(kept: str, *args: str) -> dict[str, list[str]]:
    main(["daily", "--run", ".", "--kept", kept, "--out", "plan.json", *args])
    return json.loads(Path("plan.json").read_text())["dropped"]


@pytest.mark.parametrize("kept", [[], ["first", "second", "unknown"]])
def test_daily_rejects_empty_or_foreign_kept_lists(run: Path, kept: list[str]) -> None:
    main(["reduce", "--recording", str(run), "--out", "pick"])
    with pytest.raises(ValueError, match="nonempty.*same recording"):
        DailyPick(run.parent, kept)


def test_daily_keeps_the_literal_operation_a_percentage_lost(run: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main(
        [
            "reduce",
            "--recording",
            str(run),
            "--out",
            "pick",
            "--openapi",
            "api.json",
            "--base-path",
            "/v",
            "--budgets",
            "50",
        ]
    )
    assert "2 of 4" in capsys.readouterr().out
    Path("api.json").unlink()
    assert _daily("pick/50.txt") == {}
    assert "full suite" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stopped:
        main(["daily", "--check", "plan.json"])
    assert stopped.value.code == 1
    assert "never left out" in capsys.readouterr().out


@pytest.mark.parametrize("damage", ["missing", "old", "broken", "items", "layout", "marks", "traffic"])
def test_missing_or_changed_evidence_stops_export(run: Path, capsys: pytest.CaptureFixture[str], damage: str) -> None:
    main(["reduce", "--recording", str(run), "--out", "pick"])
    summary = Path("pick/reduction.json")
    if damage == "missing":
        summary.unlink()
    elif damage == "old":
        summary.write_text("{}")
    elif damage == "broken":
        summary.write_text("{")
    elif damage == "items":
        data = json.loads(summary.read_text())
        data["daily"]["items"][0] = []
        summary.write_text(json.dumps(data))
    else:
        path = {"layout": run, "marks": Path("marks.jsonl"), "traffic": Path("exchanges.jsonl")}[damage]
        path.write_text(path.read_text().replace("/v/2", "/different").replace("a" * 64, "b" * 64))
    with pytest.raises(SystemExit) as stopped:
        _daily("pick/cover.txt")
    assert stopped.value.code == 2
    assert "run reduce again" in capsys.readouterr().err
    assert not Path("plan.json").exists()


def test_daily_requires_the_pick_including_mandatory_tests_and_accepts_repair_additions(run: Path) -> None:
    Path("must.txt").write_text("first\n")
    main(["reduce", "--recording", str(run), "--out", "custom", "--keep", "must.txt"])
    Path("kept").write_text("second\n")
    with pytest.raises(SystemExit) as stopped:
        _daily("kept", "--pick", "custom")
    assert stopped.value.code == 2
    Path("kept").write_text("first\nsecond\n")
    assert _daily("kept", "--pick", "custom") == {}


def test_daily_uses_the_witness_of_an_observed_check_even_with_a_plain_test_first(run: Path) -> None:
    # First and second have the same traffic. A third test detects the same change as second.
    from lesstests.suite.layout import SuiteRecording
    from lesstests.suite.replay import Probe
    from lesstests.suite.routes import RouteShapes

    for name in ("marks.jsonl", "exchanges.jsonl"):
        path = Path(name)
        row = json.loads(path.read_text().splitlines()[-1])
        if name == "marks.jsonl":
            row.update(test="third", start_ns=3, end_ns=3)
        else:
            row.update(ns=3)
        with path.open("a") as out:
            print(json.dumps(row), file=out)
    main(["join", "--run", "."])
    recording = SuiteRecording.load(run)
    call = recording.calls[-1]
    shapes = RouteShapes.learn(recording.calls)
    change = next(iter(Probe.groups(0, shapes.operation(call), call))).changes[0].to_dict()
    change["answer"] = 1
    tests = {name: {"reason": "", "checks": [] if name == "first" else [change]} for name in recording.tests}
    data = {"recording_sha256": hashlib.sha256(run.read_bytes()).hexdigest(), "tests": tests}
    Path("looks.json").write_text(json.dumps(data))
    Path("must.txt").write_text("first\nsecond\n")
    main(["reduce", "--recording", str(run), "--out", "pick", "--looks", "looks.json", "--keep", "must.txt"])
    Path("looks.json").unlink()
    assert _daily("pick/cover.txt") == {"third": ["first", "second"]}


def test_direct_sources_require_a_positive_recording_time(tmp_path: Path) -> None:
    layout = tmp_path / "suite.jsonl"
    layout.write_text(json.dumps({"tests": ["a"], "sources": {"a": "a" * 64}, "recorded": 0}))
    with pytest.raises(ValueError, match="Invalid in process sources"):
        DailyItems.direct(layout)


def test_the_plan_names_files_whose_tests_always_run(run: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: a file without a hash costs its savings in the open, not under the word changed."""
    marks = [json.loads(line) for line in Path("marks.jsonl").read_text().splitlines()]
    marks[1] |= {"test": "jest#src%2Fapi.test.ts/second@1", "source": None}
    Path("marks.jsonl").write_text("".join(json.dumps(mark) + "\n" for mark in marks))
    main(["join", "--run", "."])
    main(["reduce", "--recording", str(run), "--out", "pick"])
    _daily("pick/cover.txt")
    output = capsys.readouterr().out
    assert "1 of 2 tests run every time" in output
    assert "src/api.test.ts (1)" in output
