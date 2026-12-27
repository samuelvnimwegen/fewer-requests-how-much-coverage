import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.daily_jvm import DailyJvm
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles, PytestSources
from lesstests.suite.rotation import Rotation
from lesstests.suite.watch import Watch

# The days from Friday 25 December 2026 to Friday 1 January 2027 with a turn, for 5 workdays. Counted with sha256sum.
TURNS = {
    "tests/test_api.py::test_copy": ["2026-12-29"],
    "tests/test_api.py::test_copy[é]": ["2026-12-25", "2026-12-26", "2026-12-27", "2027-01-01"],
    "mocha#test%2Fapi.js/pets copy": ["2026-12-30"],
    "pets.ApiTest#copy": ["2026-12-29"],
}
WEEK = [(date(2026, 12, 25) + timedelta(days=i)).isoformat() for i in range(8)]
TEST = "import pytest\n\ndef test_kept(): pass\n\n@pytest.mark.parametrize('n', range(20))\ndef test_copy(n): pass\n"


def _save(path: Path, kept: str, copies: list[str], digest: str | None, **more: object) -> None:
    sources = dict.fromkeys([kept, *copies], digest)
    dropped = {copy: [kept] for copy in copies}
    plan = {"version": 2, "rotate": 5, "recorded": int(time.time()), "sources": sources, "dropped": dropped}
    path.write_text(DailyPlan.encode({k: v for k, v in (plan | more).items() if v is not None}))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A pytest file with 20 copies of one kept test and a plan that rotates."""
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "test_api.py"
    path.write_text(TEST)
    digest = PytestSources(tmp_path, {path}).digest(path)
    copies = [f"test_api.py::test_copy[{i}]" for i in range(20)]
    _save(tmp_path / "daily.json", "test_api.py::test_kept", copies, digest)
    return tmp_path


def _pytest(folder: Path, day: str) -> tuple[int, set[str], str]:
    command = [sys.executable, "-m", "pytest", "-v", "-p", "lesstests.suite.plugin", "--lesstests-daily", "daily.json"]
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", LESSTESTS_DAY=day)
    result = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True)
    ran = {line.split()[0] for line in result.stdout.splitlines() if "PASSED" in line}
    return result.returncode, ran, result.stdout + result.stderr


def test_python_follows_the_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: the turn of a test depends only on its id and the day."""
    found = {test: [] for test in TURNS}
    for day in WEEK:
        monkeypatch.setenv("LESSTESTS_DAY", day)
        for test, days in found.items():
            if Rotation(5).due(test):
                days.append(day)
    assert found == TURNS


def test_node_follows_the_table(tmp_path: Path) -> None:
    """Requirement: Mocha, Jest and Vitest choose the same tests as Python on the same day."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text("""
const plan = JSON.parse(require("node:fs").readFileSync(process.env.LESSTESTS_DAILY));
console.log("due", JSON.stringify(Object.keys(plan.due)), "out", Object.keys(plan.dropped).length);
""")
    opened = {OpenedFiles.rule: OpenedFiles.digest(tmp_path, OpenedFiles.rule)}
    _save(tmp_path / "daily.json", "mocha#test%2Fapi.js/kept", list(TURNS), "a" * 64, opened=opened)
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "mocha", "--daily", "daily.json"]
    found = {test: [] for test in TURNS}
    for day in WEEK:
        env = dict(os.environ, LESSTESTS_DAY=day)
        output = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, encoding="utf-8").stdout
        due = json.loads(output.partition("due ")[2].partition(" out")[0])
        assert f"out {len(TURNS) - len(due)}" in output
        assert f"0 of these ran because it was their turn. Repeat this choice with LESSTESTS_DAY={day}." in output
        for test in due:
            found[test].append(day)
    assert found == TURNS
    result = subprocess.run(command, cwd=tmp_path, env=dict(os.environ, LESSTESTS_DAY="2026-2-30"), capture_output=True)
    assert result.returncode == 1 and b"Expected LESSTESTS_DAY as a date" in result.stderr


@pytest.mark.parametrize("workdays", [2, 3, 5, 7, 10, 30])
def test_each_test_has_one_turn_in_every_row_of_workdays(monkeypatch: pytest.MonkeyPatch, workdays: int) -> None:
    """Requirement: a team that never pushes in the weekend still runs each left out test in time."""
    turns = {f"test_{i}": [] for i in range(100)}
    start = date(2026, 1, 1)
    days = [day for i in range(200) if (day := start + timedelta(days=i)).weekday() < 5]
    for i, day in enumerate(days):
        monkeypatch.setenv("LESSTESTS_DAY", day.isoformat())
        rotation = Rotation(workdays)
        for test, found in turns.items():
            if rotation.due(test):
                found.append(i)
    for found in turns.values():
        assert found[0] < workdays
        assert {b - a for a, b in zip(found, found[1:], strict=False)} <= {workdays}


def test_pytest_runs_every_copy_once_a_week_and_can_repeat_a_day(project: Path) -> None:
    """Requirement: the choice of a red run can be made again on another day."""
    turns = []
    for day in WEEK[3:]:
        status, ran, output = _pytest(project, day)
        assert status == 0, output
        assert "test_api.py::test_kept" in ran
        assert f"{len(ran)} ran, {21 - len(ran)} left out, 0 new or changed" in output
        line = f"{len(ran) - 1} of these ran because it was their turn. Repeat this choice with LESSTESTS_DAY={day}."
        assert line in output
        assert _pytest(project, day)[1] == ran
        turns += sorted(ran - {"test_api.py::test_kept"})
    assert sorted(turns) == sorted(f"test_api.py::test_copy[{i}]" for i in range(20))


def test_a_changed_test_does_not_count_as_a_turn(project: Path) -> None:
    """Requirement: only tests that would have stayed out count as a turn."""
    (project / "test_api.py").write_text(TEST + "\n")
    _, ran, output = _pytest(project, "2026-12-28")
    assert len(ran) == 21
    assert "0 of these ran because it was their turn." in output


def test_the_jvm_gets_only_the_tests_that_stay_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a JUnit or TestNG method runs on its turn and the output says so."""
    _save(tmp_path / "daily.json", "pets.ApiTest#kept", ["pets.ApiTest#copy"], "a" * 64)
    rows = [{"test": f"pets.ApiTest#{name}", "outcome": "passed", "source": "a" * 64} for name in ("kept", "copy")]
    (tmp_path / "marks").write_text("".join(json.dumps(row) + "\n" for row in rows))
    for day in ("2026-12-28", "2026-12-29"):
        monkeypatch.setenv("LESSTESTS_DAY", day)
        daily = DailyJvm(tmp_path / "daily.json", "junit")
        assert bool(daily.plan.dropped) == (day not in TURNS["pets.ApiTest#copy"])
    assert daily._check(tmp_path / "marks") == 0
    assert "2 ran, 0 left out" in (output := capsys.readouterr().out)
    assert "1 of these ran because it was their turn. Repeat this choice with LESSTESTS_DAY=2026-12-29." in output


@pytest.mark.parametrize("more", [{"rotate": 1}, {"rotate": True}, {"rotate": "7"}, {"version": 1}, {"rotate": None}])
def test_a_broken_plan_is_refused(project: Path, more: dict[str, object]) -> None:
    """Requirement: the field and version 2 belong together, so an older version refuses the plan."""
    digest = "a" * 64
    _save(project / "daily.json", "test_api.py::test_kept", ["test_api.py::test_copy[0]"], digest, **more)
    with pytest.raises(ValueError, match="Invalid daily plan"):
        DailyPlan(project / "daily.json")
    if node := shutil.which("node"):
        command = [node, str(Watch.plugin_folder() / "run.cjs"), "mocha", "--daily", "daily.json"]
        result = subprocess.run(command, capture_output=True, text=True)
        assert result.returncode == 1 and "Invalid daily plan" in result.stderr


@pytest.mark.parametrize("day", ["20261228", "2026-W53-1", "2026-02-30", "today"])
def test_a_wrong_day_stops_the_run(project: Path, day: str) -> None:
    """Requirement: a typing error never changes the choice in silence."""
    status, _, output = _pytest(project, day)
    assert status == pytest.ExitCode.USAGE_ERROR
    assert "Expected LESSTESTS_DAY as a date such as 2026-12-28." in output


def test_the_option_only_adds_to_the_plan(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: a plan without the option stays the same, and the option adds one field."""
    (tmp_path / "test_api.py").write_text("def test_kept(): pass\ndef test_copy(): pass\n")
    command = [sys.executable, "-m", "pytest", "-p", "lesstests.suite.plugin", "--lesstests-marks", "run/marks.jsonl"]
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", LESSTESTS_SOURCES="1")
    subprocess.run(command, cwd=tmp_path, env=env, check=True, capture_output=True)
    run = tmp_path / "run"
    starts = [json.loads(line)["start_ns"] for line in (run / "marks.jsonl").read_text().splitlines()]
    calls = [{"ns": start, "method": "GET", "target": "/x", "status": 200} for start in starts]
    (run / "exchanges.jsonl").write_text("".join(json.dumps(call) + "\n" for call in calls))
    (run / "kept.txt").write_text("test_api.py::test_kept\n")
    cli.main(["join", "--run", str(run)])
    options = ["--out", str(run / "pick"), "--keep", str(run / "kept.txt"), "--budgets", "50"]
    cli.main(["reduce", "--recording", str(run / "suite.jsonl"), *options])
    daily = ["daily", "--run", str(run), "--pick", str(run / "pick"), "--kept", str(run / "kept.txt"), "--out"]
    cli.main([*daily, str(tmp_path / "a.json")])
    capsys.readouterr()
    cli.main([*daily, str(tmp_path / "b.json"), "--rotate", "7"])
    assert "Each of them still runs on one of every 7 workdays." in capsys.readouterr().out
    plain, rotating = (json.loads((tmp_path / name).read_text()) for name in ("a.json", "b.json"))
    assert plain["version"] == 1 and "rotate" not in plain and plain["dropped"]
    del plain["checksum"], rotating["checksum"]
    assert rotating == plain | {"version": 2, "rotate": 7}
    with pytest.raises(SystemExit):
        cli.main([*daily, str(tmp_path / "c.json"), "--rotate", "1"])
    assert not (tmp_path / "c.json").exists()
