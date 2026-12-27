import http.client
from collections.abc import Iterator
from pathlib import Path

import pytest

from lesstests.suite.control import Control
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
