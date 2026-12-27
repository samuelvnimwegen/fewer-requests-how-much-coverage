"""Keep passing tests with an unreadable request even when they have no other traffic."""

import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.watch import Mark, SuiteJoin


def test_join_keeps_only_final_passing_owners_and_counts_other_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marks = [
        Mark("retry", 1, 3, "passed"),
        Mark("retry", 7, 9, "passed"),
        Mark("fail", 10, 12, "failed"),
        Mark("skip", 13, 15, "skipped"),
        Mark("broken", 16, 20, "passed"),
    ]
    rows = [{"ns": ns, "error": "closed"} for ns in (2, 5, 11, 14)]
    rows.extend(
        [
            {"ns": 21, "sent_ns": 16, "target": "/x", "error": "closed"},
            {"ns": 19, "method": "POST", "error": "closed"},
            {"ns": 19, "method": "GET", "target": "/cut", "status": 200, "error": "Incomplete fetch answer"},
            {"ns": 19, "answered": True, "error": "late"},
            {"ns": 8, "method": "POST", "target": "/x", "error": "closed"},
        ]
    )
    log = tmp_path / "exchanges.jsonl"
    log.write_text("".join(json.dumps(row) + "\n" for row in rows))
    join = SuiteJoin(marks)
    suite = join.recording(log)
    head, count = join.write(tmp_path)
    assert head.unanswered == 8 and count == 1
    assert head.head["incomplete_requests"] == {"broken": 3}
    assert join.with_requests == {"broken", "retry"}
    path = tmp_path / "suite.jsonl"
    assert suite == SuiteRecording.load(path)
    out = tmp_path / "pick"
    cli.main(["reduce", "--recording", str(path), "--out", str(out), "--report"])
    output = capsys.readouterr()
    assert output.err.count("4 unanswered requests belong to no passing test") == 1
    assert "1 test had a request that could not be recorded in full" in output.out
    assert (out / "cover.txt").read_text().splitlines() == ["retry", "broken"]
    assert "always kept" in (out / "report.md").read_text()
    cli.main(["why", "broken", "--recording", str(path), "--pick", str(out)])
    assert "could not be recorded in full" in capsys.readouterr().out


def test_unreadable_only_works_with_looks_daily_and_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path, out, looks = tmp_path / "suite.jsonl", tmp_path / "pick", tmp_path / "looks"
    mark = {"test": "case", "start_ns": 1, "end_ns": 9, "source": "a" * 64, "outcome": "passed"}
    (tmp_path / "marks.jsonl").write_text(json.dumps(mark) + "\n")
    (tmp_path / "exchanges.jsonl").write_text('{"ns":2,"error":"closed"}\n')
    cli.main(["join", "--run", str(tmp_path)])
    cli.main(["looks", "--recording", str(path), "--out", str(looks), "--run", "unused {tests} {report}"])
    data = json.loads((looks / "looks.json").read_text())
    assert data["runs"] == 0 and data["tests"]["case"]["reason"] == "incomplete request"
    args = ["reduce", "--recording", str(path), "--out", str(out), "--report", "--looks", str(looks / "looks.json")]
    cli.main([*args, "--budgets", "cover", "100"])
    assert "belong to no passing test" not in capsys.readouterr().err
    assert (out / "cover.txt").read_text().splitlines() == ["case"]
    assert (out / "100.txt").read_text().splitlines() == ["case"]
    assert "always kept" in (out / "report.html").read_text()
    plan = tmp_path / "day.json"
    cli.main(["daily", "--run", str(tmp_path), "--kept", str(out / "cover.txt"), "--out", str(plan)])
    assert json.loads(plan.read_text())["dropped"] == {}


def test_combined_recording_unifies_uploads_and_unreadable_requests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second, out = tmp_path / "first", tmp_path / "second", tmp_path / "out"
    call = Call("upload", "POST", "/", 401, incomplete_upload=True)
    SuiteRecording(["upload"], {"upload": "passed"}, [call]).save(first)
    tests = ["lost", "copy", "also"]
    calls = [Call(test, "POST", "/", 401) for test in tests[1:]]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls, unanswered=1, incomplete_requests={"lost": 1}).save(
        second
    )
    args = ["reduce", "--recording", str(first), "--recording", str(second), "--same-api", "--out", str(out)]
    cli.main([*args, "--report", "--budgets", "cover", "50"])
    message = "2 tests had a request that could not be recorded in full. They are always kept."
    assert capsys.readouterr().out.count(message) == 1
    assert (out / "report.md").read_text().count(message) == 1
    for budget in ("cover", "50"):
        assert (out / f"{budget}.txt").read_text().splitlines() == ["upload", "lost"]
        assert (out / f"part-2/{budget}.txt").read_text().splitlines() == ["lost"]
    with pytest.raises(SystemExit):
        cli.main([*args, "--out", str(tmp_path / "small"), "--budgets", "25"])
    assert "cannot fit" in capsys.readouterr().err


def test_older_readers_stop_and_the_real_count_survives(tmp_path: Path) -> None:
    path = tmp_path / "suite.jsonl"
    suite = SuiteRecording(["case"], {"case": "passed"}, [], 3, 1, incomplete_requests={"case": 1})
    suite.save(path)
    head = json.loads(path.read_text())

    # Every released reader converts this field with int and prints the text of the error.
    with pytest.raises(ValueError, match="Update lesstests"):
        int(head["unowned"])
    assert SuiteRecording.load(path).unowned == 3
    assert "incomplete_requests" not in SuiteRecording(["case"], {"case": "passed"}, [], 3, 1).head


@pytest.mark.parametrize("bad", [[], {"other": 1}, {"case": 0}, {"case": True}, {"case": 2}, {"failed": 1}])
def test_bad_incomplete_counts_are_refused(tmp_path: Path, bad: object) -> None:
    path = tmp_path / "suite.jsonl"
    head = {"tests": ["case", "failed"], "outcomes": {"case": "passed", "failed": "failed"}, "unanswered": 1}
    path.write_text(json.dumps(dict(head, incomplete_requests=bad)) + "\n")
    with pytest.raises(ValueError, match="incomplete_requests"):
        SuiteRecording.load(path)


def test_auto_keeps_a_passing_test_with_only_an_unreadable_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite.auto import AutoRun

    def record(run: AutoRun, suite: object, before: str | None) -> int:
        recording = SuiteRecording(["case"], {"case": "passed"}, [], unanswered=1, incomplete_requests={"case": 1})
        recording.save(run.out / "suite.jsonl")
        return 0

    monkeypatch.setattr(AutoRun, "_record", record)
    out = tmp_path / "run"
    cli.main(["auto", "--in-process", "--out", str(out), "--", "python", "-m", "pytest"])
    assert (out / "pick/cover.txt").read_text().splitlines() == ["case"]
