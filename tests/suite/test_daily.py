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
    assert saved["sources"]["test_both.py::test_both"] == hashlib.sha256(original).hexdigest()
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
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    plan = {
        "version": 1,
        "recorded": int(time.time()) - 172800,
        "sources": {kept: digest, copy: digest},
        "dropped": {copy: [kept]},
    }
    (tmp_path / "plan.json").write_text(DailyPlan.encode(plan))
    args = ("--lesstests-daily", "plan.json")
    filtered = _pytest(tmp_path, *args, "-k", "copy")
    assert filtered.returncode == 0
    assert "test_copy PASSED" in filtered.stdout
    assert "1 ran, 0 left out, 0 new or changed, recording 2d" in filtered.stdout
    skipped = _pytest(tmp_path, *args)
    assert skipped.returncode == 1
    assert "covering test did not run" in skipped.stdout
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
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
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
