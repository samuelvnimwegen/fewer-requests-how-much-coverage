from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from fake_jacoco import FakeJaCoCo
from fake_restcov import FakeRestCov

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.bench.versions import VersionPlan
from lesstests.coverage.code import RecordingCode
from lesstests.coverage.jacoco import ServerCode
from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.merge.merge_and_plan import PlanStudy
from lesstests.record.policies import Once
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.record.test_recorder import Recorder
from lesstests.select.baselines import FastPlusPlus, SuiteTexts
from lesstests.select.selection import Budget
from lesstests.select.selection_comparison import SelectionStudy
from lesstests.subject.java import JavaTest, Outcome, RunResult

TEST = JavaTest("example.Api", "get")
OTHER = JavaTest("example.Api", "post")
PASS = RunResult(Outcome.PASSED, 1, 0)
CRASH = RunResult(Outcome.ERROR, 1, 7)


def _recorder(recording: Recording, *results: RunResult, once: bool = False) -> Recorder:
    proxy = MagicMock()
    proxy.log.take.return_value = ([], [])
    runner = Mock()
    runner.run.side_effect = results
    return Recorder(Mock(), runner, Mock(), proxy, recording, Once() if once else None)


@pytest.mark.parametrize("exit_code", [None, 0, 7])
def test_one_missing_verdict_retries_then_keeps_going(
    tmp_path: Path, exit_code: int | None, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = Recording(tmp_path)
    error = RunResult(Outcome.ERROR, 1, exit_code)
    recorder = _recorder(recording, error, error, PASS)
    recorder.run({}, tests=[TEST, OTHER])
    lost, passed = recording.records()
    assert lost.outcome is Outcome.ERROR
    assert ("timed out" if exit_code is None else f"exit code {exit_code}") in lost.reason
    assert passed == RecordedTest(OTHER, Outcome.PASSED, 1)
    assert [r.before for r in recorder.resets] == [TEST, TEST, OTHER]
    output = capsys.readouterr().out
    assert "Tests without a verdict (1)" in output and TEST.id in output and OTHER.id not in output
    assert recording.meta()["finished"]
    _recorder(recording, RunResult(Outcome.FAILED, 1, 1)).run({}, tests=[TEST, OTHER])
    assert recording.records() == [RecordedTest(TEST, Outcome.FAILED, 1), passed]


def test_retry_obeys_the_reset_policy_and_keeps_a_real_failure(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recorder = _recorder(recording, CRASH, RunResult(Outcome.FAILED, 1, 1), once=True)
    recorder.run({}, tests=[TEST])
    assert len(recorder.resets) == 1
    assert recording.records() == [RecordedTest(TEST, Outcome.FAILED, 1)]


def test_three_consecutive_missing_verdicts_stop_the_run(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    tests = [JavaTest("example.Api", f"a{i}") for i in range(6)]
    recorder = _recorder(recording, CRASH, CRASH, PASS, *([CRASH] * 6))
    with pytest.raises(RuntimeError, match="3 consecutive"):
        recorder.run({}, tests=tests)
    assert [r.test for r in recording.records()] == tests[:5]
    assert "finished" not in recording.meta()


def test_resume_replaces_an_old_error_even_in_a_finished_recording(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.save(RecordedTest(TEST, Outcome.ERROR, 1))
    recording.write_meta({"finished": "then"})
    _recorder(recording, PASS).run({}, tests=[TEST])
    assert recording.records() == [RecordedTest(TEST, Outcome.PASSED, 1)]


def test_coverage_and_picks_exclude_traffic_without_a_verdict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = Recording(tmp_path / "rec")
    spec = tmp_path / "spec.json"
    spec.write_text('{"openapi":"3.0.0","paths":{"/get":{"get":{}},"/post":{"get":{}}}}')
    recording.write_meta({"spec": str(spec)})
    for test, outcome in [(TEST, Outcome.ERROR), (OTHER, Outcome.FAILED)]:
        request = HttpRequest("GET", f"/{test.method}", Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(test, outcome, 1, [exchange]))
    saved = tmp_path / "coverage.json"
    SuiteCoverage({TEST: CoverageSet(), OTHER: CoverageSet()}, CoverageSet(), {}).save(saved)
    assert SuiteCoverage.load_if_current(saved, recording) is None
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    assert "tests 1, requests 1" in capsys.readouterr().out
    assert set(coverage.per_test) == {OTHER}
    assert [i.key for i in coverage.full.items] == ["GET /post HTTP/1.1"]
    coverage.save(saved)
    assert SuiteCoverage.load_if_current(saved, recording) is not None
    texts = SuiteTexts.of(recording)
    assert set(texts.texts) == {OTHER}
    suites = SelectionStudy(recording, coverage, restcov, [Budget(1)], 1, 1, baselines=[FastPlusPlus(texts)])
    assert [s.tests for s in suites.run(tmp_path / "study")] == [[OTHER], [OTHER]]
    PlanStudy(recording, coverage).run(tmp_path / "plan")
    plan = VersionPlan.load(tmp_path / "plan" / "plan.json")
    assert [v.tests for v in plan.versions] == [[OTHER], [OTHER]]


def test_coverage_refuses_a_recording_stopped_before_the_last_test(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.write_meta({"started": "then", "tests": 2})
    recording.save(RecordedTest(TEST, Outcome.PASSED, 1))
    with pytest.raises(ValueError, match="Resume"):
        SuiteCoverage.measure(recording, Mock(), tmp_path / "coverage")


def test_a_stopped_retry_cannot_reuse_old_records_to_look_complete(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.write_meta({"started": "then", "tests": 1})
    recording.save(RecordedTest(TEST, Outcome.ERROR, 1))
    with pytest.raises(ValueError, match="Resume"):
        SuiteCoverage.measure(recording, FakeRestCov(), tmp_path / "coverage")


def test_code_coverage_drops_a_dump_without_a_verdict_even_after_a_cached_check(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    (recording.classes_folder / "classes").mkdir(parents=True)
    recording.exec_of(TEST).parent.mkdir(parents=True)
    for number, test in enumerate((TEST, OTHER)):
        recording.save(RecordedTest(test, Outcome.PASSED, 1))
        recording.exec_of(test).write_text(f"line:{number}")
    report = (
        '<report><package name="a"><counter type="LINE" missed="98" covered="2"/>'
        '<counter type="BRANCH" missed="100" covered="0"/>'
        '<counter type="METHOD" missed="100" covered="0"/></package></report>'
    )
    server = ServerCode("a", ("classes",), 8083)
    assert RecordingCode([recording], FakeJaCoCo(tmp_path, report), server).check().covered.lines == 2
    recording.save(RecordedTest(TEST, Outcome.ERROR, 1))
    report = report.replace('missed="98" covered="2"', 'missed="99" covered="1"')
    code = RecordingCode([recording], FakeJaCoCo(tmp_path, report), server)
    assert code.recorded() == (recording.exec_of(OTHER),)
    assert code.check().covered.lines == 1
