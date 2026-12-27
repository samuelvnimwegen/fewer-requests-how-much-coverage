import json
from pathlib import Path

import pytest

from lesstests import cli


@pytest.mark.parametrize("quiet", [0, 1, 4])
def test_passing_tests_without_recorded_calls_are_visible_but_stay_out_of_the_pick(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], quiet: int
) -> None:
    names = ["zeta", "beta", "alpha", "gamma"][:quiet]
    outcomes = {"red": "failed", "later": "skipped", "busy": "passed", **dict.fromkeys(names, "passed")}
    rows = [
        {"test": test, "start_ns": i * 10, "end_ns": i * 10 + 5, "outcome": outcome}
        for i, (test, outcome) in enumerate(outcomes.items())
    ]
    (tmp_path / "marks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    call = {"ns": 21, "method": "GET", "target": "/pets", "status": 200, "request_body": "", "answer_body": ""}
    (tmp_path / "exchanges.jsonl").write_text((json.dumps(call) + "\n") * 2)
    cli.main(["join", "--run", str(tmp_path)])
    joined = capsys.readouterr().out
    out = tmp_path / "out"
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(out), "--report"])
    printed = capsys.readouterr().out
    assert (out / "cover.txt").read_text() == "busy\n"
    assert json.loads((out / "reduction.json").read_text())["no_requests"] == quiet
    notice = f"{quiet} passing test{'s' if quiet != 1 else ''} with no recorded request"
    for text in [joined, printed, (out / "report.md").read_text(), (out / "report.html").read_text()]:
        assert (notice in text) is bool(quiet)
    if quiet:
        assert "address" in printed
        assert all(test in printed for test in names[:3])
        assert all(test not in printed for test in ["gamma", "red", "later"])


def test_examples_hide_echoed_credentials_and_keep_the_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from lesstests.suite.layout import Call, SuiteRecording

    names = ["exampleone", "exampletwo", "examplethree"]
    tests = ["busy", *names]
    calls = [Call("busy", "GET", f"/pets?password={name}", 200) for name in names]
    recording = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls, 0).save(recording)
    out = tmp_path / "out"

    cli.main(["reduce", "--recording", str(recording), "--out", str(out), "--report"])

    printed = capsys.readouterr().out
    for text in [printed, (out / "report.md").read_text(), (out / "report.html").read_text()]:
        assert "3 passing tests with no recorded request" in text
        assert all(name not in text for name in names)
    assert printed.count("(hidden)") >= 3
    assert json.loads((out / "reduction.json").read_text())["no_requests"] == 3
