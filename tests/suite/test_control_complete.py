import http.client
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.control import Control
from lesstests.suite.robot import RobotCases
from lesstests.suite.watch import MARKS, SuiteJoin


@pytest.fixture
def rejected(tmp_path: Path) -> Iterator[Control]:
    control = Control(tmp_path / MARKS, 0)
    control.start()
    try:
        yield control
    finally:
        with pytest.raises(ValueError):
            control.stop()
        with pytest.raises(ValueError):
            SuiteJoin.read(control.path)


@pytest.mark.parametrize("stopped", ["begin", "start", "passed", "failed", "skipped"])
def test_a_helper_that_disappears_cannot_leave_usable_marks(tmp_path: Path, stopped: str) -> None:
    control = Control(tmp_path / MARKS, 0)
    control.start()
    try:
        Control.send(control.port, "begin", "")
        if stopped != "begin":
            Control.send(control.port, "start", "one")
        if stopped not in ("begin", "start"):
            Control.send(control.port, stopped, "one")
    finally:
        with pytest.raises(ValueError, match="Record the full suite again"):
            control.stop()
    with pytest.raises(ValueError, match="Record the full suite again"):
        SuiteJoin.read(tmp_path / MARKS)


@pytest.mark.parametrize(
    "steps",
    [
        ["done"],
        ["begin", "begin"],
        ["begin", "done"],
        ["start", "passed", "begin"],
        ["begin", "start", "done"],
        ["begin", "start", "failed", "done", "done"],
        ["begin", "start", "failed", "done", "start"],
    ],
)
def test_boundaries_are_ordered_and_final(rejected: Control, steps: list[str]) -> None:
    for event in steps[:-1]:
        Control.send(rejected.port, event, "" if event in ("begin", "done") else "one")
    last = steps[-1]
    with pytest.raises(ValueError):
        Control.send(rejected.port, last, "" if last in ("begin", "done") else "two")


def test_a_malformed_done_cannot_publish_marks(rejected: Control) -> None:
    for event in ("begin", "start", "passed"):
        Control.send(rejected.port, event, "" if event == "begin" else "one")
    client = http.client.HTTPConnection("127.0.0.1", rejected.port, timeout=3)
    try:
        client.request("POST", "/done", b"", headers={"Content-Length": "bad"})
        assert client.getresponse().status == 400
    finally:
        client.close()


@pytest.mark.parametrize(("tags", "message"), [(["robot:exit"], ""), ([], "Execution terminated by signal")])
def test_robot_refuses_synthetic_failures_and_interrupts(tmp_path: Path, tags: list[str], message: str) -> None:
    cases = RobotCases(None, None)
    data = SimpleNamespace(source=Path("stop.robot"), name="stopped")
    cases.start_test(data, None)
    cases.end_test(data, SimpleNamespace(status="FAIL", tags=tags, message=message))
    with pytest.raises(ValueError, match="Record the full suite again"):
        cases.finish(1, tmp_path / "report.xml")
    assert not (tmp_path / "report.xml").exists()


@pytest.mark.parametrize("stop", [False, True])
def test_serial_helper_only_completes_after_validation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stop: bool
) -> None:
    def execute(cases: RobotCases, args: list[str]) -> int:
        cases.mark("one", "start")
        cases.mark("one", "failed")
        if stop:
            cases.error = "Robot stopped early."
        return 1

    control = Control(tmp_path / MARKS, 0)
    control.start()
    monkeypatch.setattr(RobotCases, "execute", execute)
    monkeypatch.setattr(sys, "argv", ["robot", "--control", str(control.port), "--", "tests"])
    try:
        with pytest.raises(SystemExit) as result:
            RobotCases.main()
        assert result.value.code == (2 if stop else 1)
    finally:
        if stop:
            with pytest.raises(ValueError, match="Record the full suite again"):
                control.stop()
        else:
            control.stop()
    if stop:
        with pytest.raises(ValueError, match="Record the full suite again"):
            SuiteJoin.read(control.path)
    else:
        assert SuiteJoin.read(control.path).marks[0].outcome == "failed"


def test_robot_keeps_an_ordinary_failure_that_mentions_the_signal_text() -> None:
    cases = RobotCases(None, None)
    data = SimpleNamespace(source=Path("stop.robot"), name="failed")
    cases.start_test(data, None)
    cases.end_test(
        data, SimpleNamespace(status="FAIL", tags=[], message="Missing text: Execution terminated by signal")
    )
    cases.finish(1, None)


def test_robot_counts_a_skip_that_ran_again_as_a_failed_attempt(tmp_path: Path) -> None:
    """Requirement: The robotframework-retryfailed listener turns a failed attempt into a skip before we see it."""
    cases = RobotCases(None, None)
    data = SimpleNamespace(source=Path("pets.robot"), name="Gets Rex")
    for status in ("SKIP", "PASS"):
        cases.start_test(data, None)
        cases.end_test(data, SimpleNamespace(status=status, tags=[], message=""))
    report = JUnitReport(tmp_path / "report.xml")
    cases.finish(0, report.path)
    test = cases.identity(data)
    assert report.retried([test], JUnitIds()) == [test]
