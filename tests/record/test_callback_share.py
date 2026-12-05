from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.callback_share import CallbackShare, ClassShare, Sender
from lesstests.record.recording import OutsideRecord, RecordedTest, Recording
from lesstests.subject.java import JavaTest, Outcome


def _exchanges(count: int) -> list[Exchange]:
    return [
        Exchange(HttpRequest("GET", f"/loans/{number}", Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
        for number in range(count)
    ]


def _recording(folder: Path) -> Recording:
    recording = Recording(folder)
    recording.save(RecordedTest(JavaTest("it.LoanTest", "pays"), Outcome.PASSED, 1.0, _exchanges(3)))
    recording.save(RecordedTest(JavaTest("it.LoanTest", "closes"), Outcome.PASSED, 1.0, _exchanges(1)))
    recording.save(RecordedTest(JavaTest("it.FundTest", "reads"), Outcome.PASSED, 1.0, _exchanges(2)))
    recording.save_outside(
        [
            OutsideRecord("it.LoanTest.pays", "before each CleanupExtension", _exchanges(4)),
            OutsideRecord("it.LoanTest.closes", "before each CleanupExtension", _exchanges(4)),
            OutsideRecord("it.LoanTest.pays", "after each CleanupExtension", _exchanges(3)),
            OutsideRecord("it.LoanTest", "@BeforeAll setUp", _exchanges(1)),
            OutsideRecord("", "suite", _exchanges(1)),
            OutsideRecord("it.FundTest", "after all", [], ["GET /funds: upstream closed"]),
        ]
    )
    return recording


def test_outside_records_come_back_as_saved(tmp_path: Path) -> None:
    recording = _recording(tmp_path)
    records = recording.outside_records()
    assert [(record.owner, record.callback, record.requests) for record in records][:2] == [
        ("it.LoanTest.pays", "before each CleanupExtension", 4),
        ("it.LoanTest.closes", "before each CleanupExtension", 4),
    ]
    assert records[-1].errors == ["GET /funds: upstream closed"]
    assert records[0].exchanges[1].request.target == "/loans/1"


def test_a_recording_without_outside_exchanges_reads_as_none(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.save(RecordedTest(JavaTest("it.FundTest", "reads"), Outcome.PASSED, 1.0, _exchanges(2)))
    share = CallbackShare.of(recording)
    assert recording.outside_records() == []
    assert share.classes == [ClassShare("it.FundTest", 2, 0)]
    assert share.senders == []


def test_counts_split_body_and_outside_per_class(tmp_path: Path) -> None:
    share = CallbackShare.of(_recording(tmp_path))
    assert share.classes == [
        ClassShare(CallbackShare.NO_CLASS, 0, 1),
        ClassShare("it.FundTest", 2, 0),
        ClassShare("it.LoanTest", 4, 12),
    ]
    assert (share.body, share.outside) == (6, 13)
    assert share.classes[-1].outside_share == pytest.approx(0.75)


def test_senders_add_up_over_tests_and_the_biggest_come_first(tmp_path: Path) -> None:
    share = CallbackShare.of(_recording(tmp_path))
    assert share.senders == [
        Sender("it.LoanTest", "before each CleanupExtension", 8),
        Sender("it.LoanTest", "after each CleanupExtension", 3),
        Sender(CallbackShare.NO_CLASS, "suite", 1),
        Sender("it.LoanTest", "@BeforeAll setUp", 1),
    ]


def test_command_prints_the_senders_and_the_sum(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _recording(tmp_path)
    main(["callback-share", "--recording", str(tmp_path), "--top", "1"])
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].split() == ["8", "it.LoanTest", "before", "each", "CleanupExtension"]
    assert "after each" not in "\n".join(lines)
    assert lines[-1].split() == ["6", "13", "68.4%", "sum"]
