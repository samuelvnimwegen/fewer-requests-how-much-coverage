import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from lesstests import cli
from lesstests.select import selection
from lesstests.suite.layout import Call, SuiteRecording


def _args(tmp_path: Path) -> list[str]:
    path = tmp_path / "suite.jsonl"
    tests = ["b", "c", "a"]
    calls = [Call("a", "GET", "/a", 200), Call("b", "GET", "/b", 200)]
    calls.extend([Call("c", "GET", "/a", 200), Call("c", "GET", "/b", 200)])
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(path)
    return ["reduce", "--recording", str(path), "--out", str(tmp_path / "out"), "--report"]


def _result(status: int, x: list[float] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        status=status, success=status == 0, message="solver stopped", x=x, mip_dual_bound=1.0000000000000002, fun=1
    )


def test_limited_cover_is_verified_and_labelled_everywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stop(*args: Any, **kwargs: Any) -> Any:
        assert kwargs["options"] == {"mip_rel_gap": 0.0, "time_limit": 0.5}
        return _result(1, [1, 1, 0])

    args = _args(tmp_path)
    # The smaller cover needs an extra request, so the timed list must stay.
    recording = SuiteRecording.load(tmp_path / "suite.jsonl")
    recording.calls.append(Call("c", "GET", "/b", 200))
    recording.save(tmp_path / "suite.jsonl")
    with monkeypatch.context() as patch:
        patch.setattr(selection, "milp", stop)
        cli.main([*args, "--solver-seconds", "0.5"])
    out = tmp_path / "out"
    assert (out / "cover.txt").read_text() == "b\na\n"
    pick = json.loads((out / "reduction.json").read_text())["picks"]["cover"]
    assert pick["proven"] is False
    assert pick["lower_bound"] == 1
    for text in [
        capsys.readouterr().out,
        *((out / name).read_text() for name in ("reduction.md", "reduction.json", "report.md", "report.html")),
    ]:
        assert "not proven smallest" in text
        assert "--solver-seconds" in text
        assert "2 tests found" in text
        assert "at least 1" in text
        assert "Smallest cover" not in text
        assert "uses the fewest tests" not in text
    cli.main(args)
    assert not (out / "reduction.md").exists()
    assert "not proven" not in (out / "report.md").read_text()
    assert (out / "cover.txt").read_text() == "c\n"


@pytest.mark.parametrize(
    ("status", "chosen", "reason"),
    [(1, None, "no cover"), (1, [1, 0, 0], "cover every item"), (2, None, "infeasible"), (4, None, "solver stopped")],
)
def test_no_false_cover_and_no_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    chosen: list[float] | None,
    reason: str,
) -> None:
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: _result(status, chosen))
    with pytest.raises(SystemExit, match=reason):
        cli.main([*_args(tmp_path), "--solver-seconds", "1"])
    assert not (tmp_path / "out" / "cover.txt").exists()


def test_timeout_on_request_cost_keeps_the_first_valid_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results = iter([_result(0, [0, 0, 1]), _result(1)])
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: next(results))
    cli.main([*_args(tmp_path), "--solver-seconds", "1"])
    assert (tmp_path / "out" / "cover.txt").read_text() == "c\n"
    assert "The request count may still improve." in capsys.readouterr().out


@pytest.mark.parametrize("seconds", ["0", "-1", "inf", "nan"])
def test_limit_must_be_positive_and_finite(tmp_path: Path, seconds: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main([*_args(tmp_path), "--solver-seconds", seconds])
    assert error.value.code == 2
    assert "positive finite" in capsys.readouterr().err


def test_time_limited_family_cover_is_not_a_minimum(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = selection.milp

    def stop_cover(*args: Any, **kwargs: Any) -> Any:
        assert kwargs["options"]["time_limit"] == 2
        if len(args[0]) == 3:
            return _result(1, [1, 1, 0])
        return real(*args, **kwargs)

    monkeypatch.setattr(selection, "milp", stop_cover)
    cli.main([*_args(tmp_path), "--solver-seconds", "2", "--budgets", "cover", "33"])
    out = tmp_path / "out"
    limited = json.loads((out / "limits.json").read_text())["33%"]
    assert limited["tests_for_all"] is None
    assert limited["families"]["operation"]["tests_for_all"] is None
    assert "Keeping every item takes 2" not in (out / "report.md").read_text()


def test_unknown_loss_when_the_report_solver_times_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.suite import report

    def stop(*args: Any, **kwargs: Any) -> Any:
        assert kwargs["options"] == {"mip_rel_gap": 0.0, "time_limit": 5}
        return _result(1)

    monkeypatch.setattr(report, "milp", stop)
    path = tmp_path / "suite.jsonl"
    tests = ["a", "b", "c"]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), [Call(t, "GET", "/" + t, 200) for t in tests]).save(path)
    out = tmp_path / "out"
    cli.main(
        ["reduce", "--recording", str(path), "--out", str(out), "--report", "--budgets", "33", "--solver-seconds", "5"]
    )
    limits = json.loads((out / "limits.json").read_text())["33%"]
    assert limits["tests_for_all"] == 3
    assert limits["families"]["operation"]["minimum_loss"] is None
    assert "Unknown" in (out / "report.md").read_text()


def test_solver_failure_without_a_time_limit_is_a_cli_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: _result(4))
    with pytest.raises(SystemExit, match="solver stopped"):
        cli.main(_args(tmp_path))
    assert not (tmp_path / "out" / "cover.txt").exists()


def test_budget_timeout_does_not_save_unproven_picks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: _result(1, [1, 1, 0]))
    with pytest.raises(SystemExit, match="proving budget coverage"):
        cli.main([*_args(tmp_path), "--solver-seconds", "1", "--budgets", "cover", "50"])
    assert not (tmp_path / "out" / "cover.txt").exists()
    assert not (tmp_path / "out" / "50.txt").exists()


def test_timed_cover_counts_listed_tests_in_the_lower_bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(cost: list[float], **kwargs: Any) -> Any:
        assert kwargs["options"] == {"mip_rel_gap": 0.0, "time_limit": 0.5}
        return _result(1, [1, 0] if len(cost) == 2 else [0, 0, 1])

    monkeypatch.setattr(selection, "milp", stop)
    keep = tmp_path / "must.txt"
    keep.write_text("a\n")
    cli.main([*_args(tmp_path), "--keep", str(keep), "--solver-seconds", "0.5"])
    result = json.loads((tmp_path / "out/reduction.json").read_text())["picks"]["cover"]
    assert result["lower_bound"] == result["tests"] == 2
    assert "2 tests found, at least 2 are needed" in result["warning"]


def test_solver_warning_cannot_overwrite_keep_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    args = _args(tmp_path)
    keep = tmp_path / "out/reduction.md"
    keep.parent.mkdir()
    keep.write_text("a\n")
    answers = iter([_result(1, [1, 0]), _result(1, [0, 0, 1])])
    monkeypatch.setattr(selection, "milp", lambda *args, **kwargs: next(answers))
    with pytest.raises(SystemExit):
        cli.main([*args, "--keep", str(keep), "--solver-seconds", "0.5"])
    assert keep.read_text() == "a\n"


@pytest.mark.parametrize("incumbent", [None, [0, 1, 0]])
def test_request_timeout_preserves_ids_and_recognizes_proven_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], incumbent: list[float] | None
) -> None:
    args = _args(tmp_path)
    tests = ["a", "b", "c"]
    calls = [Call(test, "GET", "/x", 200) for test in [*tests, "c"]]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(tmp_path / "suite.jsonl")
    results = iter([_result(0, [1, 0, 0]), _result(1, incumbent)])
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: next(results))
    cli.main([*args, "--solver-seconds", "1"])
    assert next(results, None) is None
    out = tmp_path / "out"
    assert (out / "cover.txt").read_text() == ("b\n" if incumbent else "a\n")
    assert "warning" not in json.loads((out / "reduction.json").read_text())["picks"]["cover"]
    assert "not proven" not in capsys.readouterr().out
    assert "Smallest cover" in (out / "report.md").read_text()
    assert not (out / "reduction.md").exists()


def test_request_timeout_does_not_certify_an_expensive_incumbent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _args(tmp_path)
    tests = ["a", "b"]
    calls = [Call(test, "GET", "/x", 200) for test in ["a", "b", "b"]]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(tmp_path / "suite.jsonl")
    results = iter([_result(0, [1, 0]), _result(1, [0, 1])])
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: next(results))
    cli.main([*args, "--solver-seconds", "1"])
    assert (tmp_path / "out" / "cover.txt").read_text() == "b\n"
    assert "The request count may still improve." in capsys.readouterr().out


def test_smaller_timed_cover_is_still_unproven(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: _result(1, [1, 1, 0]))
    cli.main([*_args(tmp_path), "--solver-seconds", "1"])
    out = tmp_path / "out"
    assert (out / "cover.txt").read_text() == "c\n"
    pick = json.loads((out / "reduction.json").read_text())["picks"]["cover"]
    assert pick["tests"] == 1 and pick["requests"] == 2
    assert pick["proven"] is False
    assert "not proven smallest" in (out / "report.md").read_text()


@pytest.mark.parametrize(
    ("fields", "incumbent", "expected", "greedy_size"),
    [
        (["1234", "125", "346"], [1, 1, 1], ["c", "b"], 2),  # The first greedy choice becomes redundant.
        (["03456", "01356", "01346", "02567", "1235"], [0, 0, 1, 1, 0], ["d", "c"], 3),
        (["12", "12", "34"], [0, 1, 1], ["c", "b"], 2),  # Keep the incumbent on a tie.
    ],
)
def test_timed_cover_respects_run_order_and_never_takes_a_worse_list(
    fields: list[str], incumbent: list[float], expected: list[str], greedy_size: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite.pick import SuitePicker

    monkeypatch.setattr(selection, "milp", lambda *a, **kw: _result(1, incumbent))
    tests = list("abcde"[: len(fields)])
    calls = [
        Call(t, "GET", "/x", 200, answer_body=json.dumps(dict.fromkeys(names, 1)).encode())
        for t, names in zip(tests, fields, strict=True)
    ]
    recording = SuiteRecording(tests[::-1], dict.fromkeys(tests, "passed"), calls)
    picker = SuitePicker(recording, solver_seconds=1)
    assert len(picker.remaining.greedy(picker.requests)) == greedy_size
    pick = picker.pick(selection.CoverBudget())
    assert pick.tests == expected
    assert "not proven smallest" in pick.warning


def test_keep_counts_against_the_improved_timed_cover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    keep = tmp_path / "must.txt"
    keep.write_text("a\n")
    answers = iter([_result(1, [1, 0]), _result(1, [1, 1, 0])])
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: next(answers))
    cli.main([*_args(tmp_path), "--keep", str(keep), "--solver-seconds", "1"])
    pick = json.loads((tmp_path / "out" / "reduction.json").read_text())["picks"]["cover"]
    assert pick["only_keep"] == 1
    assert (tmp_path / "out" / "cover.txt").read_text() == "b\na\n"


def test_no_greedy_pass_when_the_solver_proves_the_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.suite.pick import RemainingItems

    def unexpected(*args: Any) -> None:
        pytest.fail("A proven count needs no greedy pass")

    monkeypatch.setattr(RemainingItems, "greedy", unexpected)
    cli.main(_args(tmp_path))
    answers = iter([_result(0, [0, 0, 1]), _result(1)])
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: next(answers))
    cli.main([*_args(tmp_path), "--solver-seconds", "1"])


def test_greedy_cannot_hide_an_invalid_timed_result(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    args = _args(tmp_path)
    recording = SuiteRecording.load(tmp_path / "suite.jsonl")
    recording.calls.append(Call("c", "GET", "/missing", 200))
    recording.save(tmp_path / "suite.jsonl")
    monkeypatch.setattr(selection, "milp", lambda *a, **kw: _result(1, [1, 1, 0]))
    with pytest.raises(SystemExit, match="cover every item"):
        cli.main([*args, "--solver-seconds", "1"])
    assert not (tmp_path / "out" / "cover.txt").exists()
