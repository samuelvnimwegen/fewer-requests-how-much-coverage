import subprocess
from pathlib import Path
from typing import Any

import pytest

from lesstests.record.proxy import Address
from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.bruno import Bruno, Flow
from lesstests.suite.watch import MARKS, SuiteJoin, Watch


@pytest.fixture
def collection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "bruno.json").write_text("{}")
    for folder in ("seed", "check #1"):
        path = tmp_path / folder
        path.mkdir()
        (path / "create.bru").touch()
        (path / "folder.bru").touch()
    (tmp_path / "check #1/get.bru").touch()
    return tmp_path


def _suite(file: str, *, fail: bool = False, skip: bool = False) -> str:
    case = '<testcase status="fail"><failure /></testcase>' if fail else '<testcase status="pass"/>'
    return (
        f'<testsuite file="{file}" errors="0" failures="{int(fail)}" skipped="{int(skip)}" tests="1">{case}</testsuite>'
    )


def test_whole_flows_run_in_list_order_and_repair_sees_one_outcome_per_folder(
    collection: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert command[:2] == ["bru", "run"]
        assert "--parallel" not in command
        seen.append(command[2])
        assert command[command.index("--env-var") + 1] == "api=http://local"
        report = Path(command[command.index("--reporter-junit") + 1])
        assert not report.exists()
        failed = command[2] == "check #1"
        body = _suite(command[2] + "/create.bru")
        if failed:
            body += _suite("check #1/get.bru", fail=True)
        report.write_text(f"<testsuites>{body}</testsuites>")
        return subprocess.CompletedProcess(command, int(failed))

    monkeypatch.setattr(subprocess, "run", run)
    ids = ["bruno#seed", "bruno#check #1"]
    report = collection / "pick.xml"
    Bruno("http://local", ids).run(report=report)
    assert seen == ["seed", "check #1"]
    assert JUnitReport(report).red(ids, JUnitIds()) == {"bruno#check #1"}


@pytest.mark.parametrize(
    "ids",
    [[], ["seed"], ["bruno#."], ["bruno#../seed"], ["bruno#--option"], ["bruno#seed", "bruno#seed"], ["bruno#empty"]],
)
def test_ambiguous_or_empty_selections_stop_before_execution(collection: Path, ids: list[str]) -> None:
    (collection / "empty").mkdir()
    with pytest.raises(ValueError):
        Bruno("http://local", ids)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("", 0),
        (_suite("seed/create.bru"), 0),
        (_suite("seed/create.bru") * 2, 0),
        (_suite("check #1/create.bru") + _suite("seed/create.bru"), 0),
        (_suite("check #1/create.bru") + _suite("check #1/get.bru", skip=True), 0),
        (_suite("check #1/create.bru") + _suite("check #1/get.bru", fail=True), 0),
        (_suite("check #1/create.bru") + _suite("check #1/get.bru"), 1),
        (_suite("check #1/create.bru") + _suite("check #1/get.bru"), 255),
    ],
)
def test_broken_chains_and_inconsistent_verdicts_are_never_green(collection: Path, body: str, code: int) -> None:
    path = collection / "report.xml"
    path.write_text(f"<testsuites>{body}</testsuites>")
    with pytest.raises(ValueError):
        Flow("check #1").passed(path, code)


def test_control_marks_each_flow_once_and_continues_after_a_failed_flow(
    collection: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Flow, "run", lambda flow, api: flow.name == "seed")
    local = Address("127.0.0.1", 0)
    with Watch(local, local, collection / "run", control=0) as watch:
        assert not Bruno("http://local", ["bruno#check #1", "bruno#seed"]).run(watch.control_port)
    marks = SuiteJoin.read(collection / "run" / MARKS).marks
    assert [(mark.test, mark.outcome) for mark in marks] == [("bruno#check #1", "failed"), ("bruno#seed", "passed")]


def test_an_incomplete_flow_leaves_no_repair_report(collection: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def partial(flow: Flow, api: str) -> bool:
        if flow.name == "seed":
            return True
        raise ValueError("Incomplete report")

    monkeypatch.setattr(Flow, "run", partial)
    report = collection / "partial.xml"
    with pytest.raises(ValueError, match="Incomplete"):
        Bruno("http://local", ["bruno#seed", "bruno#check #1"]).run(report=report)
    assert not report.exists()


def test_a_folder_with_no_assertions_cannot_pass(collection: Path) -> None:
    report = collection / "report.xml"
    report.write_text(
        '<testsuites><testsuite file="seed/create.bru" tests="0" errors="0" failures="0" skipped="0"/></testsuites>'
    )
    with pytest.raises(ValueError, match="No checks"):
        Flow("seed").passed(report, 0)
