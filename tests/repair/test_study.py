import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from fake_runner import FAKE_RUNNER

from lesstests import cli
from lesstests.repair.loop import OutOfRuns
from lesstests.repair.suite_repair import AloneStudy, RepairReport, Scope

ORDER = ["t.py::setup", "t.py::other", "t.py::needs_setup", "t.py::last"]


def _run(tests: list[str]) -> set[str]:
    return {"t.py::needs_setup"} if "t.py::needs_setup" in tests and "t.py::setup" not in tests else set()


def test_a_scope_is_the_first_group_the_whole_match_or_the_whole_suite() -> None:
    """Requirement: The pattern names the server of a test, and without one every test shares a server."""
    test = "tests/a.py::TestX::test_y"
    assert Scope(re.compile(r"^(.*)::")).of(test) == "tests/a.py::TestX"
    assert Scope(re.compile(r"^[^:]+")).of(test) == "tests/a.py"
    assert Scope(re.compile("nothing")).of(test) == ""
    assert Scope().of(test) == ""


def test_a_green_list_is_left_as_it_is(tmp_path: Path) -> None:
    """Requirement: A list that passes alone costs its repeat runs and nothing more."""
    runs: list[list[str]] = []
    study = AloneStudy(ORDER, ["t.py::last", "t.py::other"], Scope(), lambda tests: runs.append(tests) or set())
    summary = study.repair(tmp_path)
    assert runs == [["t.py::other", "t.py::last"]] * 2
    assert (summary["red_alone"], summary["repairs"], summary["green"]) == ([], [], True)
    assert (tmp_path / "repaired.txt").read_text() == "t.py::other\nt.py::last\n"


def test_a_red_test_is_repaired_and_the_repaired_list_is_checked(tmp_path: Path) -> None:
    """Requirement: The needed test comes back, and the repaired list runs again in full."""
    summary = AloneStudy(ORDER, ["t.py::needs_setup", "t.py::last"], Scope(), _run).repair(tmp_path)
    assert summary["red_alone"] == ["t.py::needs_setup"]
    assert summary["repairs"][0]["added"] == ["t.py::setup"]
    assert (summary["kept"], summary["repaired"], summary["final_runs"], summary["green"]) == (2, 3, [[], []], True)
    assert (tmp_path / "repaired.txt").read_text() == "t.py::setup\nt.py::needs_setup\nt.py::last\n"
    assert json.loads((tmp_path / "repair.json").read_text()) == summary


def test_a_test_that_is_red_in_one_run_only_is_reported_and_left_alone(tmp_path: Path) -> None:
    """Requirement: Only a test that is red in every run alone counts, since a flaky one has another cause."""
    results = iter([{"t.py::last"}, set()])
    summary = AloneStudy(ORDER, ["t.py::last"], Scope(), lambda tests: next(results)).repair(tmp_path)
    assert (summary["red_alone"], summary["red_in_some_runs"], summary["repairs"]) == ([], ["t.py::last"], [])
    assert summary["green"] is False


def test_a_test_no_candidate_fixes_leaves_the_list_not_green(tmp_path: Path) -> None:
    """Requirement: The summary never calls a list green while a kept test is still red."""
    summary = AloneStudy(ORDER, ["t.py::last"], Scope(), lambda tests: {"t.py::last"}).repair(tmp_path)
    assert (summary["repairs"][0]["repaired"], summary["repaired"], summary["green"]) == (False, 1, False)
    assert "NOT green" in RepairReport(summary).markdown()


def test_a_kept_test_outside_the_order_is_refused() -> None:
    """Requirement: Both lists must name the same tests, or the plan order is unknown."""
    with pytest.raises(ValueError, match="t.py::gone"):
        AloneStudy(ORDER, ["t.py::gone"], Scope(), _run)


def test_a_list_that_gives_no_report_stops_the_study(tmp_path: Path) -> None:
    """Requirement: Without two usable runs of the picked list nothing can be said about it."""
    with pytest.raises(RuntimeError, match="usable report"):
        AloneStudy(ORDER, ["t.py::last"], Scope(), lambda tests: None).repair(tmp_path)


class _Crash:
    """A runner whose process dies in `needs_setup` when `setup` did not run before it."""

    def __init__(self, *, red: str = "") -> None:
        self.red = red
        self.runs: list[list[str]] = []

    def __call__(self, tests: list[str]) -> set[str] | None:
        self.runs.append(tests)
        if "t.py::needs_setup" in tests and "t.py::setup" not in tests:
            return None
        return {self.red}.intersection(tests)


@pytest.mark.parametrize("scope", [Scope(), Scope(re.compile("::(.)"))])
def test_a_dropped_test_that_prevents_a_crash_comes_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scope: Scope
) -> None:
    """Requirement: A list that gives no report is repaired when an earlier test gives it one."""
    order = [f"t.py::a{i}" for i in range(6)] + ORDER
    run = _Crash()
    summary = AloneStudy(order, order[-2:], scope, run).repair(tmp_path)
    assert summary["green"] and summary["no_report_without"] == ["t.py::setup"]
    assert (summary["kept"], summary["repaired"], summary["red_alone"]) == (2, 3, [])
    assert (tmp_path / "repaired.txt").read_text().splitlines() == [ORDER[0], *ORDER[2:]]
    assert run.runs[2] == order
    # The last two runs check the whole repaired list again.
    assert run.runs[-2:] == [[ORDER[0], *ORDER[2:]]] * 2
    assert "gave no usable report" in capsys.readouterr().err
    assert "gave no report without `t.py::setup`" in RepairReport(summary).markdown()


def test_a_test_that_did_not_run_never_counts_as_passed(tmp_path: Path) -> None:
    """Requirement: A crash with no fix in the recorded list stops without a repaired list."""
    order = [*ORDER, "t.py::crash"]

    def run(tests: list[str]) -> set[str] | None:
        return None if "t.py::crash" in tests else set()

    with pytest.raises(RuntimeError, match="adding dropped tests back did not help"):
        AloneStudy(order, order[-1:], Scope(), run).repair(tmp_path)
    assert not (tmp_path / "repaired.txt").exists() and not (tmp_path / "repair.json").exists()


def test_a_list_with_a_report_in_only_some_runs_is_not_searched(tmp_path: Path) -> None:
    """Requirement: A crash that comes and goes is no proof of a missing test."""
    results = iter([None, set()])
    with pytest.raises(RuntimeError, match="usable report"):
        AloneStudy(ORDER, ORDER[2:], Scope(), lambda tests: next(results)).repair(tmp_path)


def test_a_red_test_is_still_repaired_after_a_crash(tmp_path: Path) -> None:
    """Requirement: The search for a report accepts red kept tests, which then get their own repair."""
    order = ["t.py::login", *ORDER]

    def run(tests: list[str]) -> set[str] | None:
        if _run(tests):
            return None
        return {"t.py::last"} if "t.py::login" not in tests else set()

    summary = AloneStudy(order, order[-2:], Scope(), run).repair(tmp_path)
    assert summary["green"] and summary["red_alone"] == ["t.py::last"]
    assert summary["no_report_without"] == ["t.py::setup"]
    assert summary["repairs"][0]["added"] == ["t.py::login"]


def test_a_failing_dropped_test_is_not_kept_to_prevent_a_crash(tmp_path: Path) -> None:
    """Requirement: A candidate that is red itself is dropped again."""
    summary = AloneStudy(ORDER, ORDER[2:], Scope(), _Crash(red="t.py::other")).repair(tmp_path)
    assert summary["green"] and summary["no_report_without"] == ["t.py::setup"]


@pytest.mark.parametrize(("limit", "added"), [(2, None), (3, 2), (4, 1)])
def test_the_run_limit_also_stops_the_search_for_a_report(tmp_path: Path, limit: int, added: int | None) -> None:
    """Requirement: Out of runs, the smallest list that gave a report is saved but not called green."""
    crash = _Crash()

    def run(tests: list[str]) -> set[str] | None:
        if len(crash.runs) == limit:
            raise OutOfRuns
        return crash(tests)

    study = AloneStudy(ORDER, ORDER[2:], Scope(), run)
    if added is None:
        with pytest.raises(RuntimeError, match="usable report"):
            study.repair(tmp_path)
    else:
        summary = study.repair(tmp_path)
        assert len(summary["no_report_without"]) == added and not summary["green"]


def test_out_of_runs_before_the_final_check_is_not_green(tmp_path: Path) -> None:
    """Requirement: A repaired list that was not run twice is not called green."""
    calls: list[list[str]] = []

    def limited(tests: list[str]) -> set[str]:
        if len(calls) == 5:
            raise OutOfRuns
        calls.append(tests)
        return _run(tests)

    summary = AloneStudy(ORDER, ["t.py::needs_setup"], Scope(), limited).repair(tmp_path)
    assert summary["repairs"][0]["added"] == ["t.py::setup"]
    assert (len(summary["final_runs"]), summary["green"]) == (1, False)


def test_the_report_names_what_came_back(tmp_path: Path) -> None:
    """Requirement: One row per red test with its candidates, the added tests and the runs it took."""
    summary = AloneStudy(ORDER, ["t.py::needs_setup"], Scope(), _run).repair(tmp_path)
    report = RepairReport(summary).markdown()
    assert "1 kept tests, 1 red alone, 0 red in some runs only." in report
    assert "| `t.py::needs_setup` | 2 | `t.py::setup` | 2 | repaired |" in report
    assert "The repaired list has 2 tests and is green in every run." in report


def test_the_repair_command_runs_the_suites_own_runner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: `repair` reads both lists, drives the command and writes the repaired list."""
    (tmp_path / "fake_runner.py").write_text(FAKE_RUNNER)
    (tmp_path / "order.txt").write_text("\n".join(ORDER) + "\n")
    (tmp_path / "kept.txt").write_text("t.py::last\n\nt.py::needs_setup\n")
    command = f"{shlex.join([sys.executable, str(tmp_path / 'fake_runner.py')])} {{file}} {{report}}"
    args = ["repair", "--order", str(tmp_path / "order.txt"), "--kept", str(tmp_path / "kept.txt")]
    cli.main([*args, "--out", str(tmp_path / "out"), "--run", command, "--scope", r"^(.*)::"])
    assert (tmp_path / "out" / "repaired.txt").read_text() == "t.py::setup\nt.py::needs_setup\nt.py::last\n"
    assert "green in every run" in capsys.readouterr().out
    assert len(list((tmp_path / "out" / "runs").iterdir())) == 6


def test_a_partial_final_check_is_reported_as_unverified(tmp_path: Path) -> None:
    results = iter([{"t.py::needs_setup"}, {"t.py::needs_setup"}, set(), set(), set(), None])
    summary = AloneStudy(ORDER, ["t.py::needs_setup"], Scope(), lambda tests: next(results)).repair(tmp_path)
    assert summary["final_runs"] == [[], None]
    assert not summary["green"]
    assert "unverified" in RepairReport(summary).markdown()


def test_an_intermittent_failure_does_not_veto_a_repair_but_counts_in_the_final_runs(tmp_path: Path) -> None:
    calls = 0

    def run(tests: list[str]) -> set[str]:
        nonlocal calls
        calls += 1
        failed = _run(tests)
        if calls != 1:
            failed.add("t.py::last")
        return failed

    summary = AloneStudy(ORDER, ["t.py::needs_setup", "t.py::last"], Scope(), run).repair(tmp_path)
    assert summary["red_in_some_runs"] == ["t.py::last"]
    assert summary["repairs"][0]["added"] == ["t.py::setup"]
    assert summary["final_runs"] == [["t.py::last"], ["t.py::last"]]
    assert not summary["green"]
    assert "still count in the final checks" in RepairReport(summary).markdown()


@pytest.mark.parametrize(
    ("other", "setup", "red"),
    [
        ("other.py::seed", "a.py::TestA::setup", "a.py::TestB::red[x::y#1]"),
        ("A#seed", "B#setup", "B#red"),
        ("App.Other#Seed", "App.Tests#Create", "App.Tests#Read(12)"),
        ("Tests.Other#seed", "Tests.Api#testAdd", "Tests.Api#testGet with data set #0"),
        ("robot/a.robot#Seed", "robot/b.robot#Add", "robot/b.robot#Read *?"),
        ("A::Test#seed", "B::Test#setup", "B::Test#red"),
        ("rspec#./a.rb[1:1]", "rspec#./b.rb[1:1]", "rspec#./b.rb[1:2]"),
        ("rspec#./a.rb[1:1] Adds [a]", "rspec#./b.rb[1:1] Adds [a]", "rspec#./b.rb[1:2] Reads [b]"),
        *[
            (f"{r}#a/seed@1", f"{r}#b/prepare@1", f"{r}#b/red@1")
            for r in ("jest", "mocha", "vitest", "node", "playwright")
        ],
    ],
)
def test_try_same_file_or_class_first_then_verify_the_whole_pick(
    tmp_path: Path, other: str, setup: str, red: str
) -> None:
    runs: list[list[str]] = []

    def run(tests: list[str]) -> set[str]:
        if len(runs) == 5:
            raise OutOfRuns
        runs.append(tests)
        return set() if setup in tests else {red}

    plan = [other, "kept", setup, red]
    result = AloneStudy(plan, ["kept", red], Scope(), run).repair(tmp_path)
    assert result["green"]
    assert result["repairs"][0]["added"] == [setup]
    assert runs == [["kept", red]] * 2 + [["kept", setup, red]] * 3


@pytest.mark.parametrize("reason", ["missing", "no_report", "other_failure"])
def test_widen_when_a_local_trial_cannot_fix_the_pick(tmp_path: Path, reason: str) -> None:
    order = ["A#seed", "B#setup", "B#red", "A#kept"]
    runs: list[list[str]] = []

    def run(tests: list[str]) -> set[str] | None:
        runs.append(tests)
        if "A#seed" in tests:
            return set()
        if "B#setup" in tests:
            return {"A#kept"} if reason == "other_failure" else None if reason == "no_report" else {"B#red"}
        return {"B#red"}

    result = AloneStudy(order, order[2:], Scope(), run).repair(tmp_path)
    assert runs[2:4] == [order[1:], order]
    assert result["green"] and result["repairs"][0]["added"] == ["A#seed"]


def test_explicit_scope_wins_over_the_file_preference(tmp_path: Path) -> None:
    order = ["A#seed", "B#setup", "B#red"]
    runs: list[list[str]] = []

    def run(tests: list[str]) -> set[str]:
        runs.append(tests)
        return set() if "B#setup" in tests else {"B#red"}

    result = AloneStudy(order, ["B#red"], Scope(re.compile(".*?")), run).repair(tmp_path)
    assert result["green"] and runs[2] == order


@pytest.mark.parametrize(
    ("other", "setup", "red"),
    [
        ("go#TestOther", "go#TestApi/seed", "go#TestApi/read#01"),
        ("postman#/1:Other", "postman#/2:Pets/1:Add", "postman#/2:Pets/2:Read"),
        ("test/a.exs:8#A.test seed", "test/b.exs:9#B.test add", "test/b.exs:12#B.test read # pets"),
    ],
)
def test_repair_uses_all_candidates_when_no_file_matches(tmp_path: Path, other: str, setup: str, red: str) -> None:
    runs: list[list[str]] = []

    def run(tests: list[str]) -> set[str]:
        runs.append(tests)
        return set() if setup in tests else {red}

    order = [other, setup, red]
    result = AloneStudy(order, [red], Scope(), run).repair(tmp_path)
    assert runs[2] == order
    assert result["green"] and result["repairs"][0]["added"] == [setup]


def test_repair_excludes_a_second_writer_even_during_the_first_run(tmp_path: Path) -> None:
    pytest.importorskip("fcntl")
    other = AloneStudy(ORDER, ORDER[:2], Scope(), _run, 1)

    def overlap(tests: list[str]) -> set[str]:
        with pytest.raises(ValueError, match="already writing"):
            other.repair(tmp_path)
        return _run(tests)

    AloneStudy(ORDER, ORDER[:1], Scope(), overlap, 1).repair(tmp_path)
    assert (tmp_path / "repaired.txt").read_text().splitlines() == ORDER[:1]
    other.repair(tmp_path)
    assert (tmp_path / "repaired.txt").read_text().splitlines() == ORDER[:2]


def test_a_test_id_cannot_break_the_table_or_its_code_mark() -> None:
    row = {"candidates": [], "added": ["a#one `two` | three"], "repaired": True, "finished": True, "runs": 1}
    summary = {
        "kept": 1,
        "red_alone": ["a#1 | x"],
        "red_in_some_runs": [],
        "no_report_without": ["a#1 | x"],
        "repairs": [{"test": "a#1 | x", **row}],
        "green": True,
        "repaired": 2,
    }
    lines = RepairReport(summary).markdown().splitlines()
    assert r"| `a#1 \| x` | 0 | `` a#one `two` \| three `` | 1 | repaired |" in lines
    assert "The list gave no report without `a#1 | x`. The repaired list has them back." in lines


def test_repair_starts_without_the_recorder() -> None:
    """Requirement: Repair only runs tests, so its start must not load the proxy, YAML or JaCoCo."""
    code = (
        "import sys, lesstests.repair.runner, lesstests.repair.suite_repair\n"
        "print({'yaml', 'http.server', 'lesstests.record.proxy', 'lesstests.coverage.jacoco'} & sys.modules.keys())"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "set()"
