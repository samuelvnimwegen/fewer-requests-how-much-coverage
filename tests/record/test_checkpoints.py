import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from lesstests.bench.benchmark import Benchmark
from lesstests.bench.versions import SuiteVersion, VersionPlan
from lesstests.coverage.restcov import CoverageSet
from lesstests.faults.run_fault_injection import FaultPlan, FaultRun
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome


def _interrupt(path: Path, text: str, **kwargs: object) -> None:
    with path.open("w", encoding="utf-8") as stream:
        stream.write(text[:1])
    raise InterruptedError


def test_interrupted_record_does_not_skip_the_test_on_resume(tmp_path: Path) -> None:
    rec = Recording(tmp_path)
    row = RecordedTest(JavaTest("Api", "get"), Outcome.PASSED, 1)
    with patch("lesstests.checkpoint.write_private", _interrupt), pytest.raises(InterruptedError):
        rec.save(row)
    assert not rec.has(row.test)
    rec.save(row)
    assert rec.records() == [row]


def test_interrupted_finish_preserves_the_start_of_a_recording(tmp_path: Path) -> None:
    rec = Recording(tmp_path)
    rec.write_meta({"started": "then"})
    with patch("lesstests.checkpoint.write_private", _interrupt), pytest.raises(InterruptedError):
        rec.write_meta({"started": "then", "finished": "now"})
    assert rec.meta() == {"started": "then"}


def test_bench_can_resume_between_its_two_initial_files(tmp_path: Path) -> None:
    plan = VersionPlan([SuiteVersion("Original", [], CoverageSet(), frozenset(), 0)])
    code = Mock(on=True)
    bench = Benchmark(plan, Mock(), Mock(), Mock(), Mock(), (Mock(), Mock()), code)
    write = Path.write_text
    calls = []

    def interrupted(path: Path, text: str, **kwargs: object) -> None:
        if calls:
            raise InterruptedError
        calls.append(path)
        write(path, text, encoding="utf-8")

    with patch("lesstests.checkpoint.write_private", interrupted), pytest.raises(InterruptedError):
        bench.run(tmp_path, 0)
    assert bench.run(tmp_path, 0) == []
    assert json.loads((tmp_path / "runs/agent.json").read_text()) == {"code_coverage": True}


def test_interrupted_first_fault_identity_leaves_no_evidence_to_reuse(tmp_path: Path) -> None:
    run = FaultRun(FaultPlan("rec", 25, 3, {}, [], {}, None, {}), tmp_path)
    with patch("lesstests.faults.run_fault_injection.write_private", _interrupt), pytest.raises(InterruptedError):
        run.run(Mock(), False, "first")
    run.run(Mock(), False, "first")
    assert json.loads((tmp_path / "kills.json").read_text())["families"] == []


def test_interrupted_bench_run_is_pending_on_resume(tmp_path: Path) -> None:
    plan = VersionPlan([SuiteVersion("Original", [], CoverageSet(), frozenset(), 0)])
    bench = Benchmark(plan, Mock(), Mock(), Mock(), Mock(), (Mock(), Mock()))
    path = tmp_path / "runs/round-1-original.json"
    write = Path.write_text

    def interrupted(target: Path, text: str, **kwargs: object) -> None:
        if target.name.startswith("round-"):
            _interrupt(target, text)
        write(target, text, encoding="utf-8")

    with patch("lesstests.checkpoint.write_private", interrupted), pytest.raises(InterruptedError):
        bench._claim(tmp_path)
        with patch.object(bench, "_session"), patch.object(bench, "_started") as start:
            start.return_value.to_dict.return_value = {"seconds": 1}
            bench.run(tmp_path, 1)
    assert not path.exists()


def test_interrupted_retry_does_not_publish_a_partial_benchmark_run(tmp_path: Path) -> None:
    version = SuiteVersion("Original", [], CoverageSet(), frozenset(), 0)
    bench = Benchmark(VersionPlan([version]), Mock(), Mock(), Mock(), Mock(), (Mock(), Mock()))
    bench._claim(tmp_path)
    failed = Mock(started=False)
    failed.to_dict.return_value = {"finished": False}
    with (
        patch.object(bench, "_once", return_value=failed),
        patch("lesstests.checkpoint.write_private", _interrupt),
        pytest.raises(InterruptedError),
    ):
        bench._started(version, 1, 1, tmp_path)
    assert not (tmp_path / "runs/round-1-original.json").exists()
    assert Benchmark.repeated(tmp_path) == 0
