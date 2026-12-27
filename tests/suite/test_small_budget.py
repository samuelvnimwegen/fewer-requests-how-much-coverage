"""One budget that cannot hold the required tests must not cost the user the other picks."""

import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording


@pytest.fixture
def source(tmp_path: Path) -> Path:
    tests = [f"t{i}" for i in range(6)]
    calls = [Call(test, "GET", f"/{test}", 200) for test in tests[:4]]
    calls += [Call(test, "POST", "/up", 401, incomplete_upload=True) for test in tests[4:]]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(path)
    return path


def _reduce(source: Path, out: Path, *options: str) -> None:
    cli.main(["reduce", "--recording", str(source), "--out", str(out), *options])


@pytest.mark.parametrize("report", [False, True])
def test_the_other_budgets_are_written_and_the_small_one_is_missing(
    source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], report: bool
) -> None:
    out = tmp_path / "pick"
    options = ["--report"] if report else []
    # The earlier recording has no forced test, so 20 percent worked then.
    before = SuiteRecording.load(source)
    early = tmp_path / "early.jsonl"
    calls = [call for call in before.calls if not call.incomplete_upload]
    SuiteRecording(before.tests, before.outcomes, calls).save(early)
    _reduce(early, out, "--budgets", "20", *options)
    assert (out / "20.txt").is_file()
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        _reduce(source, out, "--budgets", "20", "cover", "50", *options)
    assert stop.value.code == 2
    shown = capsys.readouterr()
    assert "20% cannot fit 2 tests required" in shown.err
    assert "| 20% | missing | missing | missing |" in shown.out and "| cover |" in shown.out and "| 50% |" in shown.out
    assert not (out / "20.txt").exists()
    assert len((out / "50.txt").read_text().splitlines()) == 3
    assert {"t4", "t5"} <= set((out / "cover.txt").read_text().splitlines())
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["picks"].keys() == {"cover", "50%"}
    assert summary["missing_picks"].keys() == {"20%"} and "2 tests" in summary["missing_picks"]["20%"]
    if report:
        for name in ("report.md", "report.html"):
            text = (out / name).read_text()
            assert "20%" in text and "missing" in text and "cannot fit 2 tests" in text
        assert json.loads((out / "limits.json").read_text()).keys() == {"50%"}
    cli.main(["why", "t0", "--recording", str(source), "--pick", str(out)])
    with pytest.raises(SystemExit):
        cli.main(["why", "t0", "--recording", str(source), "--pick", str(out / "20.txt")])


def test_no_budget_fits(source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "pick"
    _reduce(source, out, "--budgets", "50")
    with pytest.raises(SystemExit) as stop:
        _reduce(source, out, "--budgets", "10", "20", "--report")
    error = capsys.readouterr().err
    assert stop.value.code == 2 and "10% cannot fit" in error and "20% cannot fit" in error
    assert not list(out.glob("[0-9]*.txt"))
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["picks"] == {} and summary["missing_picks"].keys() == {"10%", "20%"}


def test_a_keep_list_and_parts(source: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    keep = tmp_path / "keep"
    keep.write_text("t0\nt1\nt2\n")
    plain = tmp_path / "plain.jsonl"
    SuiteRecording(["a", "b"], {"a": "passed", "b": "passed"}, [Call(t, "GET", "/a", 200) for t in "ab"]).save(plain)
    out = tmp_path / "pick"
    parts = ["--recording", str(plain), "--same-api", "--keep", str(keep)]
    with pytest.raises(SystemExit):
        _reduce(source, out, *parts, "--budgets", "cover", "25")
    assert "25%" in capsys.readouterr().err
    assert (out / "part-2/cover.txt").is_file() and not (out / "part-1/25.txt").exists()


def test_observed_checks_that_do_not_fit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from lesstests.select.selection import Budget, CoverBudget
    from lesstests.suite.checks import CheckedAnswers
    from lesstests.suite.pick import SuitePicker

    tests = ["a", "b", "c", "d"]
    calls = [Call(test, "GET", f"/{test}", 200) for test in tests]
    checks = CheckedAnswers({t: frozenset({("check", f"GET /{t}", "200", "null", ".x", "drop")}) for t in tests[:3]})
    picker = SuitePicker(SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls), checks=checks)
    summary = picker.reduce([Budget(0.5), CoverBudget()], tmp_path)
    assert summary["picks"].keys() == {"cover"} and "required items" in summary["missing_picks"]["50%"]
    assert not (tmp_path / "50.txt").exists()


def test_auto_reports_a_small_budget_without_a_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], source: Path
) -> None:
    from lesstests.suite.auto import AutoRun

    def record(run: AutoRun, suite: object, before: str | None) -> int:
        (run.out / "suite.jsonl").write_bytes(source.read_bytes())
        return 0

    monkeypatch.setattr(AutoRun, "_record", record)
    out = tmp_path / "run"
    with pytest.raises(SystemExit) as stop:
        cli.main(
            ["auto", "--in-process", "--out", str(out), "--budget", "20", "--repair", "--", "python", "-m", "pytest"]
        )
    shown = capsys.readouterr()
    assert stop.value.code == 2 and "20% cannot fit 2 tests" in shown.err and "suite.jsonl" in shown.err
    assert "Pick saved" not in shown.out and not (out / "checked").exists()
