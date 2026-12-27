from pathlib import Path

import pytest

from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.rerun.order import RunOrder
from lesstests.subject.java import JavaTest, Outcome


def _recording(folder: Path, names: str) -> Recording:
    recording = Recording(folder)
    for name in names:
        recording.save(RecordedTest(JavaTest("s.Api", name), Outcome.PASSED, 1.0))
    return recording


def test_the_recorded_order_sorts_by_test_id(tmp_path: Path) -> None:
    order = RunOrder.of(_recording(tmp_path, "cab"))
    assert [test.method for test in order.tests] == ["a", "b", "c"]


def test_a_saved_order_reads_back_the_same(tmp_path: Path) -> None:
    order = RunOrder.of(_recording(tmp_path / "rec", "abcdef")).shuffled(3)
    order.save(tmp_path / "orders" / "seed-3.txt")
    assert RunOrder.load(tmp_path / "orders" / "seed-3.txt") == order


def test_the_same_seed_gives_the_same_shuffle_and_keeps_every_test(tmp_path: Path) -> None:
    order = RunOrder.of(_recording(tmp_path, "abcdefghij"))
    assert order.shuffled(1) == order.shuffled(1)
    assert order.shuffled(1) != order.shuffled(2)
    assert sorted(order.shuffled(1).tests) == list(order.tests)


def test_an_order_that_names_a_test_twice_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "order.txt"
    path.write_text("s.Api.a\n\ns.Api.b\ns.Api.a\n")
    with pytest.raises(ValueError, match="more than once"):
        RunOrder.load(path)
