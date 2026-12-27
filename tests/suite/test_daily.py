import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles, PytestSources


def _pytest_hash(name: str, data: bytes) -> str:
    return hashlib.sha256(b"lesstests pytest v3\0" + name.encode() + b"\0" + hashlib.sha256(data).digest()).hexdigest()


def _pytest(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-v", "-p", "lesstests.suite.plugin", *args],
        cwd=folder,
        env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", LESSTESTS_SOURCES="1"),
        capture_output=True,
        text=True,
    )


def _export(folder: Path, kept: str, budget: str | None = None) -> Path:
    path = folder / "daily.json"
    (folder / "kept.txt").write_text(kept)
    if budget:
        cli.main(["join", "--run", str(folder)])
        cli.main(
            [
                "reduce",
                "--recording",
                str(folder / "suite.jsonl"),
                "--out",
                str(folder / "pick"),
                "--keep",
                str(folder / "kept.txt"),
                "--budgets",
                budget,
            ]
        )
    cli.main(
        [
            "daily",
            "--pick",
            str(folder / "pick"),
            "--run",
            str(folder),
            "--kept",
            str(folder / "kept.txt"),
            "--out",
            str(path),
        ]
    )
    return path


def test_daily_tracks_file_at_recording_and_requires_every_covering_test(tmp_path: Path) -> None:
    for name in ["a", "b", "both", "lost", "idle", "restored"]:
        (tmp_path / f"test_{name}.py").write_text(f"def test_{name}(): pass\n")
    record = _pytest(tmp_path, "--lesstests-marks", "marks.jsonl")
    assert record.returncode == 0
    rows = [json.loads(line) for line in (tmp_path / "marks.jsonl").read_text().splitlines()]
    targets = {"a": ["x"], "b": ["y"], "both": ["x", "y"], "lost": ["z"], "idle": [], "restored": ["x"]}
    with (tmp_path / "exchanges.jsonl").open("w") as log:
        for row in rows:
            for target in targets[row["test"].split("::test_")[1]]:
                call = {"ns": row["start_ns"], "method": "GET", "target": f"/{target}?private=value", "status": 200}
                print(json.dumps(call), file=log)
    changed = tmp_path / "test_both.py"
    original = changed.read_bytes()
    changed.write_text("def test_both(): assert False\n")
    plan = _export(tmp_path, "test_a.py::test_a\ntest_b.py::test_b\ntest_restored.py::test_restored\n", "60")
    assert "private" not in plan.read_text()
    saved = json.loads(plan.read_text())
    assert saved["sources"]["test_both.py::test_both"] == _pytest_hash("test_both.py", original)
    assert saved["dropped"] == {"test_both.py::test_both": ["test_a.py::test_a", "test_b.py::test_b"]}
    assert saved["recorded"] == rows[0]["start_ns"] // 10**9
    args = ("--lesstests-daily", "daily.json")
    result = _pytest(tmp_path, *args)
    assert result.returncode == 1
    assert "6 ran, 0 left out, 1 new or changed" in result.stdout
    changed.write_bytes(original)
    (tmp_path / "test_more.py").write_text(
        "import pytest\n@pytest.mark.parametrize('i', [1, 2])\ndef test_new(i): pass\n"
    )
    result = _pytest(tmp_path, *args)
    assert result.returncode == 0
    assert "7 ran, 1 left out, 2 new or changed" in result.stdout
    assert "recording" in result.stdout
    assert "test_new[2] PASSED" in result.stdout
    assert "test_restored PASSED" in result.stdout
    (tmp_path / "test_b.py").unlink()
    result = _pytest(tmp_path, *args)
    assert "test_both PASSED" in result.stdout
    assert "7 ran, 0 left out, 2 new or changed" in result.stdout
    assert result.returncode == 0


def test_daily_refuses_old_recordings_and_bad_plans(tmp_path: Path) -> None:
    row = {"test": "test_a", "start_ns": time.time_ns(), "end_ns": time.time_ns(), "outcome": "passed"}
    (tmp_path / "marks.jsonl").write_text(json.dumps(row))
    (tmp_path / "exchanges.jsonl").write_text("")
    with pytest.raises(SystemExit) as error:
        _export(tmp_path, "test_a\n")
    assert error.value.code == 2
    (tmp_path / "daily.json").write_text("{}")
    result = _pytest(tmp_path, "--lesstests-daily", "daily.json")
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "daily" in result.stderr


def test_js_selects_only_unchanged_covered_ids(tmp_path: Path) -> None:
    import shutil

    from lesstests.suite.watch import Watch

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text("""
const runner = new (require("node:events").EventEmitter)();
const names = process.argv.includes("partial") ? ["copy", "new"] : ["kept", "copy", "new"];
const tests = names.map(name => ({ file: "api.js", titlePath: () => [name], retriedTest: () => null }));
const suite = runner.suite = { tests, suites: [] };
new (require(process.argv.at(-1)))(runner);
runner.emit("start");
runner.emit("suite", suite);
for (const test of suite.tests) {
  console.log("ran", test.titlePath()[0]);
  runner.emit("test", test);
  runner.emit("pass", test);
}
runner.emit("suite end", suite);
runner.emit("end");
""")
    (tmp_path / "api.js").write_text("original")
    digest = hashlib.sha256(b"original").hexdigest()
    a, b = "mocha#api.js/kept@1", "mocha#api.js/copy@1"
    plan = {"version": 1, "recorded": int(time.time()), "sources": {a: digest, b: digest}, "dropped": {b: [a]}}
    plan["opened"] = {OpenedFiles.rule: OpenedFiles.digest(tmp_path, OpenedFiles.rule)}
    (tmp_path / "daily.json").write_bytes(DailyPlan.encode(plan).replace("\n", "\r\n").encode())
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "mocha", "--daily", "daily.json"]
    result = subprocess.check_output(command, cwd=tmp_path, text=True)
    assert "ran new" in result and "ran copy" not in result
    assert "2 ran, 1 left out, 1 new or changed" in result
    partial = subprocess.check_output([*command, "--", "partial"], cwd=tmp_path, text=True)
    assert "ran copy" in partial and "2 ran, 0 left out" in partial
    (tmp_path / "api.js").write_text("changed")
    changed = subprocess.check_output(command, cwd=tmp_path, text=True)
    assert "ran copy" in changed and "3 ran, 0 left out, 3 new or changed" in changed


def test_a_filtered_witness_restores_the_copy_and_a_skipped_witness_fails_ci(tmp_path: Path) -> None:
    path = tmp_path / "test_api.py"
    path.write_text("import pytest\n@pytest.mark.skip\ndef test_kept(): pass\ndef test_copy(): pass\n")
    kept, copy = "test_api.py::test_kept", "test_api.py::test_copy"
    digest = _pytest_hash("test_api.py", path.read_bytes())
    plan = {
        "version": 1,
        "recorded": int(time.time()) - 172800,
        "sources": {kept: digest, copy: digest},
        "dropped": {copy: [kept]},
    }
    (tmp_path / "plan.json").write_text(DailyPlan.encode(plan))
    args = ("--lesstests-daily", "plan.json")
    empty = _pytest(tmp_path, *args, "-k", "missing")
    assert empty.returncode == pytest.ExitCode.NO_TESTS_COLLECTED
    assert "0 ran, 0 left out, 0 new or changed" in empty.stdout
    filtered = _pytest(tmp_path, *args, "-k", "copy")
    assert filtered.returncode == 0
    assert "test_copy PASSED" in filtered.stdout
    assert "1 ran, 0 left out, 0 new or changed, recording 2d" in filtered.stdout
    skipped = _pytest(tmp_path, *args)
    assert skipped.returncode == 1
    assert "covering test did not run" in skipped.stdout
    assert "0 ran, 1 left out, 0 new or changed" in skipped.stdout
    assert "1 skipped, 1 deselected" in skipped.stdout
    conflict = _pytest(tmp_path, *args, "--lesstests-marks", "marks.jsonl")
    assert conflict.returncode == pytest.ExitCode.USAGE_ERROR
    assert not (tmp_path / "marks.jsonl").exists()


def test_daily_never_drops_failures_skips_retries_or_unreadable_files(tmp_path: Path) -> None:
    outcomes = [
        ("ok", "passed"),
        ("fail", "failed"),
        ("skip", "skipped"),
        ("retry", "failed"),
        ("retry", "passed"),
        ("unknown", "passed"),
        ("copy", "passed"),
    ]
    with (tmp_path / "marks.jsonl").open("w") as marks, (tmp_path / "exchanges.jsonl").open("w") as exchanges:
        for i, (name, outcome) in enumerate(outcomes):
            row = {"test": name, "outcome": outcome, "start_ns": i, "end_ns": i, "source": "a" * 64}
            if name == "unknown":
                row.pop("source")
            print(json.dumps(row), file=marks)
            print(json.dumps({"ns": i, "method": "GET", "target": "/x", "status": 200}), file=exchanges)
    plan = json.loads(_export(tmp_path, "ok\n", "25").read_text())
    assert plan["dropped"] == {"copy": ["ok"]}


def test_daily_requires_the_covering_test_to_finish_cleanup(tmp_path: Path) -> None:
    path = tmp_path / "test_api.py"
    path.write_text("""
import pytest

@pytest.fixture
def cleanup():
    yield
    pytest.skip("cleanup did not finish")

def test_kept(cleanup): pass
def test_copy(): pass
""")
    kept, copy = "test_api.py::test_kept", "test_api.py::test_copy"
    digest = _pytest_hash(path.name, path.read_bytes())
    plan = {
        "version": 1,
        "recorded": int(time.time()),
        "sources": {kept: digest, copy: digest},
        "dropped": {copy: [kept]},
    }
    (tmp_path / "daily.json").write_text(DailyPlan.encode(plan))
    result = _pytest(tmp_path, "--lesstests-daily", "daily.json")
    assert result.returncode == pytest.ExitCode.TESTS_FAILED
    assert "covering test did not run" in result.stdout
    assert "1 ran, 1 left out, 0 new or changed" in result.stdout
    assert _pytest(tmp_path, "--lesstests-daily", "daily.json", "-k", "kept").returncode == 0


@pytest.mark.parametrize(
    ("first", "retry", "expected"),
    [
        (("passed", "passed", "rerun"), ("skipped", None, "passed"), 1),
        (("passed", "rerun", "passed"), ("passed", "skipped", "passed"), 1),
        (("passed", "passed", "rerun"), ("passed", "passed", "passed"), 0),
    ],
)
def test_daily_requires_one_complete_attempt(
    tmp_path: Path, first: tuple[str, ...], retry: tuple[str | None, ...], expected: int
) -> None:
    from types import SimpleNamespace

    from lesstests.suite.plugin.daily import Daily

    path = tmp_path / "daily.json"
    plan = {"version": 1, "recorded": 1, "sources": {"kept": "a" * 64, "copy": "b" * 64}, "dropped": {"copy": ["kept"]}}
    path.write_text(DailyPlan.encode(plan))
    daily = Daily(path)
    assert (daily.left, daily.changed) == (0, 0)
    daily.required.add("kept")
    for attempt in (first, retry):
        for when, outcome in zip(("setup", "call", "teardown"), attempt, strict=True):
            if outcome:
                report = SimpleNamespace(
                    nodeid="kept", when=when, passed=outcome == "passed", skipped=outcome == "skipped", failed=False
                )
                daily.pytest_runtest_logreport(report)
    session = SimpleNamespace(exitstatus=0, config=SimpleNamespace(option=SimpleNamespace(collectonly=False)))
    daily.pytest_sessionfinish(session)
    assert session.exitstatus == expected


def _plan(root: Path, *scope: str) -> Path:
    record = _pytest(root, "--lesstests-marks", "marks.jsonl", *scope)
    assert record.returncode == 0, record.stdout + record.stderr
    marks = [json.loads(row) for row in (root / "marks.jsonl").read_text().splitlines()]
    sources = {mark["test"]: mark["source"] for mark in marks}
    dropped = {test: [test.replace("::test_copy", "::test_owner")] for test in sources if test.endswith("::test_copy")}
    path = root / "plan.json"
    path.write_text(DailyPlan.encode({"version": 1, "recorded": 1, "sources": sources, "dropped": dropped}))
    return path


def test_nested_conftest_affects_only_its_descendants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("left", "right"):
        folder = tmp_path / "tests" / name
        folder.mkdir(parents=True)
        (folder / f"test_{name}.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    fixture = tmp_path / "tests/left/conftest.py"
    fixture.write_text("import pytest\n@pytest.fixture(autouse=True)\ndef login(request): pass\n")
    plan = _plan(tmp_path)
    args = ("--lesstests-daily", str(plan))
    assert "2 ran, 2 left out" in _pytest(tmp_path, *args).stdout
    assert not DailyPlan(plan).stale(None)
    fixture.write_text(fixture.read_text().replace("pass", "assert request.node.name != 'test_copy'"))
    changed = _pytest(tmp_path, *args)
    assert changed.returncode == 1 and "3 ran, 1 left out, 2 new or changed" in changed.stdout
    assert DailyPlan(plan).stale(None)
    fixture.unlink()
    assert "3 ran, 1 left out, 2 new or changed" in _pytest(tmp_path, *args).stdout
    (tmp_path / "conftest.py").write_text("# new global fixture")
    assert "4 ran, 0 left out" in _pytest(tmp_path, *args).stdout


@pytest.mark.parametrize("name", ["utils.py", "test_support.py", "row.csv", "data.json", "data.yml", "data.yaml"])
def test_shared_inputs_include_additions_edits_and_removals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.chdir(tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_api.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    if name == "test_support.py":
        (tests / "test_api.py").write_text(
            "try:\n    import test_support\nexcept ImportError:\n    pass\n"
            "def test_owner(): pass\ndef test_copy(): pass\n"
        )
    shared = tests / name
    plan = _plan(tmp_path)
    args = ("--lesstests-daily", str(plan))
    shared.write_text("# new input")
    assert DailyPlan(plan).stale(None)
    assert "2 ran, 0 left out" in _pytest(tmp_path, *args).stdout
    plan = _plan(tmp_path)
    assert not DailyPlan(plan).stale(None)
    assert "1 ran, 1 left out" in _pytest(tmp_path, *args).stdout
    shared.write_text("# edited")
    assert DailyPlan(plan).stale(None)
    shared.unlink()
    assert DailyPlan(plan).stale(None)


def test_old_pytest_plan_runs_all_tests_even_after_a_fixture_was_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "test_api.py"
    source.write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    plan = _plan(tmp_path)
    saved = json.loads(plan.read_text())
    saved["sources"] = dict.fromkeys(saved["sources"], hashlib.sha256(source.read_bytes()).hexdigest())
    plan.write_text(DailyPlan.encode(saved))
    result = _pytest(tmp_path, "--lesstests-daily", str(plan))
    assert "2 ran, 0 left out, 2 new or changed" in result.stdout
    assert "Older pytest plans" in result.stdout
    assert DailyPlan(plan).stale(None)


def test_pytest_uses_collected_paths_and_only_loaded_conftests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\npython_files = case*.py\naddopts = --noconftest\n")
    for name in ("one", "two"):
        (tests / f"case_{name}.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    fixture = tests / "conftest.py"
    fixture.write_text("raise AssertionError('ignored')")
    plan = _plan(tmp_path)
    fixture.write_text("raise AssertionError('still ignored')")
    args = ("--lesstests-daily", str(plan))
    assert "2 ran, 2 left out" in _pytest(tmp_path, *args).stdout
    case = tests / "case_one.py"
    case.write_text(case.read_text() + "\n")
    assert "3 ran, 1 left out, 2 new or changed" in _pytest(tmp_path, *args).stdout


@pytest.mark.parametrize("name", ["helper.py", "cases.json"])
def test_shared_inputs_follow_the_outer_test_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.chdir(tmp_path)
    api = tmp_path / "hc/api/tests"
    for folder in (api / "v1/tests", tmp_path / "backend/tests"):
        folder.mkdir(parents=True)
        (folder / f"test_{folder.parent.name}.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    shared = api / name
    shared.write_text("{}")
    plan = _plan(tmp_path)
    args = ("--lesstests-daily", str(plan))
    assert not DailyPlan(plan).stale(None)
    assert "2 ran, 2 left out" in _pytest(tmp_path, *args).stdout
    shared.write_text('{"value": 1}')
    assert DailyPlan(plan).stale(None)
    assert "3 ran, 1 left out, 2 new or changed" in _pytest(tmp_path, *args).stdout


def test_partial_suite_ignores_unrelated_tests_but_follows_collected_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "tests"
    folder.mkdir()
    (folder / "__init__.py").touch()
    source = folder / "test_api.py"
    source.write_text("from .test_base import ok\ndef test_owner(): pass\ndef test_copy(): assert ok\n")
    base = folder / "test_base.py"
    base.write_text("ok = True\ndef test_base(): pass\n")
    other = folder / "test_other.py"
    other.write_text("def test_other(): pass\n")
    plan = _plan(tmp_path, "tests/test_api.py", "tests/test_base.py")
    args = ("tests/test_api.py", "tests/test_base.py", "--lesstests-daily", str(plan))
    assert "2 ran, 1 left out" in _pytest(tmp_path, *args).stdout
    other.write_text("def test_other(): assert False\n")
    assert not DailyPlan(plan).stale(None)
    assert "2 ran, 1 left out" in _pytest(tmp_path, *args).stdout
    base.write_text("ok = False\ndef test_base(): pass\n")
    assert DailyPlan(plan).stale(None)
    result = _pytest(tmp_path, *args)
    assert result.returncode == 1 and "3 ran, 0 left out" in result.stdout


@pytest.mark.parametrize(
    "statement",
    [
        "from tests.test_base import ok",
        "from . import test_base",
        "import tests.test_base as base",
        "from tests.test_base import *",
        "from importlib import import_module as load\nload('tests.test_base')",
    ],
)
def test_test_imports_reach_collected_files_via_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, statement: str
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "tests"
    folder.mkdir()
    (folder / "__init__.py").touch()
    (folder / "test_api.py").write_text("from . import helper\ndef test_owner(): pass\ndef test_copy(): pass\n")
    (folder / "helper.py").write_text(statement)
    base = folder / "test_base.py"
    base.write_text("ok = True\ndef test_base(): pass\n")
    plan = _plan(tmp_path)
    assert not DailyPlan(plan).stale(None)
    base.write_text("ok = False\ndef test_base(): pass\n")
    assert DailyPlan(plan).stale(None)
    assert "3 ran, 0 left out" in _pytest(tmp_path, "--lesstests-daily", str(plan)).stdout


def test_partial_suite_respects_custom_python_files_and_loaded_fixture_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "tests"
    folder.mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\npython_files = case_*.py\n")
    (folder / "__init__.py").touch()
    (folder / "case_api.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    (folder / "conftest.py").write_text("from tests.case_support import value")
    base = folder / "case_support.py"
    base.write_text("value = 1")
    plan = _plan(tmp_path, "tests/case_api.py")
    args = ("tests/case_api.py", "--lesstests-daily", str(plan))
    (folder / "case_other.py").write_text("def test_unrelated(): pass")
    assert not DailyPlan(plan).stale(None)
    assert "1 ran, 1 left out" in _pytest(tmp_path, *args).stdout
    base.write_text("value = 2")
    assert DailyPlan(plan).stale(None)
    assert "2 ran, 0 left out" in _pytest(tmp_path, *args).stdout


def test_a_broken_helper_beside_the_tests_brings_them_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: The daily run and the offline check both see an edited helper outside a `tests` folder."""
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "e2e"
    folder.mkdir()
    (folder / "test_api.py").write_text(
        "from support.client import ok\ndef test_owner(): pass\ndef test_copy(): assert ok\n"
    )
    helper = tmp_path / "support/client.py"
    helper.parent.mkdir()
    helper.write_text("ok = True")
    (tmp_path / "app.py").write_text("import models")
    (tmp_path / "models.py").write_text("")
    plan = _plan(tmp_path)
    args = ("--lesstests-daily", str(plan))
    (tmp_path / "models.py").write_text("changed = True")
    assert "1 ran, 1 left out" in _pytest(tmp_path, *args).stdout
    assert not DailyPlan(plan).stale(None)
    helper.write_text("ok = False")
    result = _pytest(tmp_path, *args)
    assert result.returncode == 1 and "2 ran, 0 left out" in result.stdout
    assert DailyPlan(plan).stale(None)


def test_pytest_plugins_string_loads_a_test_shaped_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").touch()
    (tmp_path / "conftest.py").write_text('pytest_plugins = ["tests.fixtures_test"]')
    plugin = tests / "fixtures_test.py"
    plugin.write_text("import pytest\n@pytest.fixture\ndef expected(): return 1\n")
    (tests / "test_api.py").write_text("def test_owner(): pass\ndef test_copy(expected): assert expected == 1\n")
    plan = _plan(tmp_path, "tests/test_api.py")
    args = ("tests/test_api.py", "--lesstests-daily", str(plan))
    assert "1 ran, 1 left out" in _pytest(tmp_path, *args).stdout
    plugin.write_text("import pytest\n@pytest.fixture\ndef expected(): return 2\n")
    result = _pytest(tmp_path, *args)
    assert result.returncode == 1 and "2 ran, 0 left out" in result.stdout
    assert DailyPlan(plan).stale(None)


@pytest.mark.parametrize(
    "loader",
    [
        "import runpy\nrunpy.run_path('tests/fixtures_test.py')",
        "from runpy import run_module as load\nload('tests.fixtures_test')",
        "loader.exec_module(module)",
        "loader.load_module('tests.fixtures_test')",
    ],
)
def test_dynamic_loaders_include_other_test_files_without_running_them(tmp_path: Path, loader: str) -> None:
    from lesstests.suite.plugin.lesstests_marks import PytestSources

    tests = tmp_path / "tests"
    tests.mkdir()
    target = tests / "test_api.py"
    target.write_text(loader)
    other = tests / "fixtures_test.py"
    other.write_text("raise AssertionError('do not run')")
    before = PytestSources(tmp_path, {target}).digest(target)
    other.write_text("raise AssertionError('changed')")
    after = PytestSources(tmp_path, {target}).digest(target)
    assert before and after and before != after


def test_a_shared_input_in_a_singular_test_folder_changes_the_digest(tmp_path: Path) -> None:
    suite = tmp_path / "test"
    suite.mkdir()
    case = suite / "test_api.py"
    case.write_text("def test_api(): pass")
    before = PytestSources(tmp_path, {case}).digest(case)
    (suite / "helper.py").write_text("value = 1")
    after = PytestSources(tmp_path, {case}).digest(case)
    assert before and after and before != after


def test_a_plan_of_another_root_folder_names_both_folders_and_a_way_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "shop"
    (project / "tests").mkdir(parents=True)
    (project / "tests/test_api.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    monkeypatch.chdir(project)

    # Pytest takes the folder around both paths as its root, since the project has no settings file.
    plan = _plan(project).rename(tmp_path / "daily.json")
    lost = _pytest(project, "tests", "--lesstests-daily", str(plan)).stdout
    assert (
        f"None of the 2 tests in the plan is in this run. Pytest uses {tmp_path} as its root folder, "
        f"but the plan fits {project}. Add --rootdir={project} to the command.\n"
    ) in lost
    assert "Record again" not in lost and "2 ran, 0 left out" in lost
    found = _pytest(project, "tests", "--lesstests-daily", str(plan), f"--rootdir={project}").stdout
    assert "1 ran, 1 left out, 0 new or changed" in found and "None of the" not in found


def test_a_plan_of_the_folder_above_fits_that_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "shop"
    (project / "tests").mkdir(parents=True)
    (project / "tests/test_api.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    monkeypatch.chdir(tmp_path)
    plan = _plan(tmp_path)
    (project / "pytest.ini").write_text("[pytest]\n")
    lost = _pytest(project, "tests", f"--lesstests-daily={plan}").stdout
    assert f"Pytest uses {project} as its root folder, but the plan fits {tmp_path}. " in lost
    assert "1 left out" in _pytest(project, "tests", f"--lesstests-daily={plan}", f"--rootdir={tmp_path}").stdout


def test_a_run_of_new_tests_only_does_not_blame_a_helper_or_guess_a_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "test_api.py").write_text("def test_owner(): pass\ndef test_copy(): pass\n")
    plan = _plan(tmp_path)
    (tmp_path / "test_new.py").write_text("def test_new(): pass\n")
    output = _pytest(tmp_path, "test_new.py", f"--lesstests-daily={plan}").stdout
    assert f"None of the 2 tests in the plan is in this run. Pytest uses {tmp_path} as its root folder.\n" in output
    assert "helper" not in output and "Record again" not in output
