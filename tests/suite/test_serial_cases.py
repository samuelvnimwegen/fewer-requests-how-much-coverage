from pathlib import Path

import pytest
from request_owners import RequestOwners

from lesstests.record.proxy import Address
from lesstests.suite.control import Control
from lesstests.suite.watch import MARKS, SuiteJoin, Watch

LOCAL = Address("127.0.0.1", 0)


def test_control_retry_only_keeps_the_final_window(tmp_path: Path) -> None:
    with Watch(LOCAL, LOCAL, tmp_path, control=0) as watch:
        assert watch.control_port
        for event in ("start", "failed", "retry", "passed"):
            Control.send(watch.control_port, event, "example#test")
    joined = SuiteJoin.read(tmp_path / MARKS)
    first, last = joined.marks
    assert RequestOwners.at(joined, tmp_path, first.start_ns, last.start_ns) == [None, "example#test"]
    assert last.outcome == "passed"


def test_cannot_retry_a_missing_test(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="retry"), Watch(LOCAL, LOCAL, tmp_path, control=0) as watch:
        assert watch.control_port
        Control.send(watch.control_port, "retry", "absent")
    with pytest.raises(ValueError, match="retry"):
        SuiteJoin.read(tmp_path / MARKS)
