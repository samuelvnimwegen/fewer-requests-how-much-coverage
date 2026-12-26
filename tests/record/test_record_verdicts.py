from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.record.recording import RecordedTest, Recorder, Recording
from lesstests.subject.java import JavaTest, Outcome, RunResult

TEST = JavaTest("example.Api", "get")


def _recorder(recording: Recording, result: RunResult) -> Recorder:
    proxy = MagicMock()
    proxy.log.take.return_value = ([], [])
    runner = Mock()
    runner.run.return_value = result
    return Recorder(Mock(), runner, Mock(), proxy, recording)


@pytest.mark.parametrize("exit_code", [None, 0, 7])
def test_a_missing_verdict_stops_record_and_resumes_at_that_test(tmp_path: Path, exit_code: int | None) -> None:
    recording = Recording(tmp_path)
    recorder = _recorder(recording, RunResult(Outcome.ERROR, 1, exit_code))
    with pytest.raises(RuntimeError, match="example.Api.get"):
        recorder.run({}, tests=[TEST])
    assert not recording.has(TEST)
    assert "finished" not in recording.meta()
    _recorder(recording, RunResult(Outcome.FAILED, 1, 1)).run({}, tests=[TEST])
    assert recording.records() == [RecordedTest(TEST, Outcome.FAILED, 1)]
    assert recording.meta()["finished"]


def test_resume_replaces_an_old_error_even_in_a_finished_recording(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.save(RecordedTest(TEST, Outcome.ERROR, 1))
    recording.write_meta({"finished": "then"})
    _recorder(recording, RunResult(Outcome.PASSED, 1, 0)).run({}, tests=[TEST])
    assert recording.records() == [RecordedTest(TEST, Outcome.PASSED, 1)]


@pytest.mark.parametrize("cached", [True, False])
def test_coverage_refuses_old_records_without_a_verdict(tmp_path: Path, cached: bool) -> None:
    recording = Recording(tmp_path)
    recording.save(RecordedTest(TEST, Outcome.ERROR, 1))
    saved = tmp_path / "coverage.json"
    SuiteCoverage({TEST: CoverageSet()}, CoverageSet(), {}).save(saved)
    with pytest.raises(ValueError, match="example.Api.get"):
        if cached:
            SuiteCoverage.load_if_current(saved, recording)
        else:
            SuiteCoverage.measure(recording, Mock(), tmp_path / "coverage")


def test_coverage_refuses_a_recording_stopped_before_the_last_test(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.write_meta({"started": "then", "tests": 2})
    recording.save(RecordedTest(TEST, Outcome.PASSED, 1))
    with pytest.raises(ValueError, match="Resume"):
        SuiteCoverage.measure(recording, Mock(), tmp_path / "coverage")
