import hashlib
import json
import time
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles

KEPT = "test_owner.py::test_kept"
COPIES = [f"test_{i}.py::test_copy[{i}]" for i in range(4)]
DIGEST = hashlib.sha256(b"raise AssertionError('Do not execute the suite')").hexdigest()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for name in [KEPT, *COPIES]:
        Path(name.split("::")[0]).write_text("raise AssertionError('Do not execute the suite')")
    plan = {
        "version": 1,
        "recorded": int(time.time()) - 3 * 86400,
        "sources": {
            name: hashlib.sha256(
                b"lesstests pytest v3\0" + name.split("::")[0].encode() + b"\0" + bytes.fromhex(DIGEST)
            ).hexdigest()
            for name in [KEPT, *COPIES]
        },
        "dropped": {name: [KEPT] for name in COPIES},
    }
    path = Path("daily.json")
    path.write_text(DailyPlan.encode(plan))
    return path


def _check(capsys: pytest.CaptureFixture[str], status: int, *args: str) -> str:
    try:
        cli.main(["daily", "--check", "daily.json", *args])
    except SystemExit as error:
        assert error.code == status
    else:
        assert status == 0
    captured = capsys.readouterr()
    if status == 2:
        assert "Traceback" not in captured.err
        return captured.err
    (line,) = captured.out.splitlines()
    return line


def test_reports_changed_files_without_claiming_deletions(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert "0 of 4" in _check(capsys, 0)
    Path("test_1.py").write_text("def test_renamed(): pass")
    line = _check(capsys, 0)
    assert "1 of 4 (25%)" in line and "1 changed or possibly removed" in line
    assert "0 in missing files" in line
    Path("test_2.py").unlink()
    line = _check(capsys, 1)
    assert "2 of 4 (50%)" in line and "1 in missing files" in line
    assert "1 (25%) affected by edits" in line
    assert "Record again" in line
    assert "3d old" in line
    Path("ids.txt").write_text("\n".join([KEPT, COPIES[0], COPIES[3]]))
    line = _check(capsys, 1, "--current", "ids.txt")
    assert "2 gone" in line and "0 changed or possibly removed" in line


def test_changed_covering_file_invalidates_all_its_copies(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    Path("test_owner.py").write_text("changed")
    line = _check(capsys, 1)
    assert "4 of 4 (100%)" in line and "1 changed or possibly removed" in line
    assert "4 (100%) affected by edits" in line
    plan = json.loads(project.read_text())
    plan["dropped"] = {}
    project.write_text(DailyPlan.encode(plan))
    assert "Record again" in _check(capsys, 1)


@pytest.mark.parametrize("data", [None, "invalid", "{}", '{"version": 1, "sources": [], "dropped": {}, "recorded": 1}'])
def test_bad_plan_is_a_usage_error(project: Path, capsys: pytest.CaptureFixture[str], data: str | None) -> None:
    if data is None:
        project.unlink()
    else:
        project.write_text(data)
    assert "daily" in _check(capsys, 2)


@pytest.mark.parametrize(
    ("prefix", "path"),
    [
        ("jest#sub%2Fa%20b.test.js/", "sub/a b.test.js"),
        ("vitest#sub%2Fa%20b.test.js/", "sub/a b.test.js"),
        ("mocha#sub%2Fa%20b.test.js/", "sub/a b.test.js"),
        ("sample.ApiTest$Inner#", "sample/ApiTest$Inner.class"),
    ],
)
def test_preserves_runner_file_names(project: Path, capsys: pytest.CaptureFixture[str], prefix: str, path: str) -> None:
    file = Path(path)
    file.parent.mkdir()
    file.write_bytes(Path("test_owner.py").read_bytes())
    plan = json.loads(project.read_text())
    plan["sources"] = {prefix + "one": DIGEST, prefix + "two": DIGEST}
    plan["dropped"] = {prefix + "two": [prefix + "one"]}
    if prefix.startswith(("jest", "vitest", "mocha")):
        plan["opened"] = {OpenedFiles.rule: OpenedFiles.digest(".", OpenedFiles.rule)}
    project.write_text(DailyPlan.encode(plan))
    assert "0 of 1" in _check(capsys, 0)
    file.write_bytes(b"edited")
    assert "1 of 1" in _check(capsys, 1)


def test_bad_option_pairs_fail_without_writing(project: Path) -> None:
    for args in [["--run", "."], ["--check", str(project), "--out", "never.json"]]:
        with pytest.raises(SystemExit) as result:
            cli.main(["daily", *args])
        assert result.value.code == 2
    assert not Path("never.json").exists()


def test_a_plan_cannot_read_files_outside_the_project(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    Path("sub").mkdir()
    plan = json.loads(project.read_text())
    plan["sources"] = {f"../{name}": DIGEST for name in [KEPT, *COPIES]}
    plan["dropped"] = {f"../{name}": [f"../{KEPT}"] for name in COPIES}
    (Path("sub") / project).write_text(DailyPlan.encode(plan))
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.chdir("sub")
        assert "5 in missing files" in _check(capsys, 1)


def test_an_unchanged_plan_that_never_saved_tests_does_not_send_me_in_circles(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plan = json.loads(project.read_text())
    plan["dropped"] = {}
    project.write_text(DailyPlan.encode(plan))
    line = _check(capsys, 1)
    assert "never left out" in line and "full suite" in line
    assert "Record again" not in line


def test_names_the_shared_file_that_brings_back_every_test(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: one edited shared file counts for all tests, so the check says which one."""
    plan = json.loads(project.read_text())
    del plan["checksum"]
    plan["opened"] = {"docs/a.py": DIGEST, "docs/b.py": DIGEST}
    project.write_text(DailyPlan.encode(plan))
    assert DailyPlan(project).stale(None)
    line, reason = capsys.readouterr().out.splitlines()
    assert "5 changed or possibly removed" in line
    assert reason == (
        "docs/a.py and 1 other changed. A test, a helper or the application opened them while the suite was recorded, "
        "so all 5 tests would run. Record again after this change."
    )
