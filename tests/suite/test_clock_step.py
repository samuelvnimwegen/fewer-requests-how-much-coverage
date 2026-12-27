import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.privacy import private_file
from lesstests.suite.control import Control
from lesstests.suite.plugin.lesstests_marks import LogStatus
from lesstests.suite.watch import ArrivalLog, SuiteJoin

EXCHANGE = Exchange(HttpRequest("GET", "/pets", Headers(), Body()), HttpResponse(200, "OK", Headers(), Body(b"{}")))


@pytest.fixture
def step(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    wall = time.time_ns
    moved = [0]
    monkeypatch.setattr(time, "time_ns", lambda: wall() + moved[0])
    return lambda ns: moved.__setitem__(0, moved[0] + ns)


def _log(folder: Path, control: Control | None = None) -> ArrivalLog:
    path = folder / "exchanges.jsonl"
    status = LogStatus(path)
    status.start()
    return ArrivalLog(private_file(path), threading.Lock(), {}, status, control)


@pytest.mark.parametrize("last", [False, True])
def test_join_refuses_a_run_in_which_the_clock_stepped_back(
    tmp_path: Path, step: Callable[[int], None], last: bool
) -> None:
    """Requirement: A step back can move a request into the time of the next test, so nobody knows its owner."""
    log = _log(tmp_path)
    log.add(EXCHANGE)
    step(-10_000_000)
    if not last:
        log.add(EXCHANGE)
    log.close()
    with pytest.raises(ValueError, match="clock moved back"):
        SuiteJoin([]).write(tmp_path)
    assert not (tmp_path / "suite.jsonl").exists()


@pytest.mark.parametrize(("size", "controlled"), [(3_600 * 10**9, False), (-(10**9), True)])
def test_a_step_forward_or_a_control_clock_keeps_the_run(
    tmp_path: Path, step: Callable[[int], None], size: int, controlled: bool
) -> None:
    log = _log(tmp_path, Control(tmp_path / "marks", 0) if controlled else None)
    log.add(replace(EXCHANGE, sent_ns=log.request_time()))
    step(size)
    log.add(replace(EXCHANGE, sent_ns=log.request_time()))
    log.close()
    assert SuiteJoin([]).write(tmp_path)[0].unowned == 2
