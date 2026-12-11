import json
import shutil
from pathlib import Path

import pytest
from fake_arms import DATA

from lesstests.arms.handin import BlindLevel, SuiteSize
from lesstests.arms.outside import BookerScore, FastApiScore, FineractScore, Registry
from lesstests.arms.scoring import ArmKind


def test_fastapi_score_reads_a_real_folder() -> None:
    """Requirement: A K27 FastAPI score keeps caught, missed and unmeasured faults apart, with sizes and runs."""
    score = FastApiScore().read(DATA / "fastapi" / "standin-scorer-1", ArmKind.PASTED)
    assert score.name == "standin-scorer-1"
    assert score.size == SuiteSize(3, 3, 172, longest_line=88)
    assert score.caught == {
        "mutants": frozenset({"M0218"}),
        "wrong_answers": frozenset({"K19_0317"}),
        "benchmark": frozenset({"R35M01"}),
    }
    assert score.missed == {
        "mutants": frozenset({"M0071"}),
        "wrong_answers": frozenset({"K19_0006"}),
        "benchmark": frozenset({"R01M01"}),
    }
    assert (score.healthy_passed, score.healthy_runs, score.false_alarms, score.harmless) == (5, 5, 0, 10)


def test_fastapi_score_without_size_or_harmless_changes(tmp_path: Path) -> None:
    """Requirement: A score without a size or harmless changes reads them as unknown, not as zero."""
    folder = tmp_path / "fastapi-opus-1"
    folder.mkdir()
    sets = {"healthy": {"caught": 1, "measured": 3, "total": 5}}
    (folder / "score.json").write_text(json.dumps({"size": None, "sets": sets}))
    (folder / "records.jsonl").write_text('{"set": "healthy", "key": "000_none", "measured": true, "caught": true}\n')
    score = FastApiScore().read(folder, ArmKind.BLIND)
    assert score.size == SuiteSize(None)
    assert (score.healthy_passed, score.healthy_runs, score.false_alarms, score.harmless) == (2, 3, None, None)
    assert score.caught == {}


def test_booker_score_reads_a_real_folder() -> None:
    """Requirement: A K27 Booker score gives its tests, cases at run time, lines, long lines and mutant records."""
    score = BookerScore().read(DATA / "booker" / "booker-opus-1", ArmKind.BLIND)
    assert score.size == SuiteSize(8, 8, 96, 0)
    assert score.caught == {"mutants": frozenset({"M0046", "M0047", "M0050"})}
    assert score.missed == {"mutants": frozenset()}
    assert (score.healthy_passed, score.healthy_runs) == (5, 5)


def test_booker_score_skips_stale_records_and_timeouts(tmp_path: Path) -> None:
    """Requirement: Records of an earlier suite do not count, and a catch by a timeout alone stays unmeasured."""
    folder = tmp_path / "booker-opus-1"
    shutil.copytree(DATA / "booker" / "booker-opus-1", folder)
    stale = json.loads((folder / "mutants" / "M0046.json").read_text())
    (folder / "mutants" / "M0099.json").write_text(json.dumps({**stale, "mutant": "M0099", "digest": "old"}))
    missed = {**stale, "mutant": "M0047", "caught": False, "caught_by_real_failure": False}
    (folder / "mutants" / "M0047.json").write_text(json.dumps(missed))
    timeout = {**stale, "mutant": "M0050", "caught_by_real_failure": False, "run_timed_out": True, "failed": {}}
    (folder / "mutants" / "M0050.json").write_text(json.dumps(timeout))
    score = BookerScore().read(folder, ArmKind.BLIND)
    assert score.caught == {"mutants": frozenset({"M0046"})}
    assert score.missed == {"mutants": frozenset({"M0047"})}


def test_fineract_has_no_reader_yet(tmp_path: Path) -> None:
    """Requirement: Fineract scores are refused with a clear message."""
    with pytest.raises(ValueError, match="no reader yet for Fineract scores"):
        FineractScore().read(tmp_path, ArmKind.BLIND)


def test_registry_labels_blind_runs(tmp_path: Path) -> None:
    """Requirement: The real registry gives a blind run its model, run number and level, and leaves controls alone."""
    registry = Registry.load(DATA / "REGISTRY.tsv")
    score = BookerScore().read(DATA / "booker" / "booker-opus-1", ArmKind.BLIND)
    labelled = registry.label(score)
    assert (labelled.model, labelled.run, labelled.level) == ("opus", 1, BlindLevel.COULD_NOT)
    control = BookerScore().read(DATA / "booker" / "booker-opus-1", ArmKind.OLD_SUITE)
    assert registry.label(control) == control
    unknown = shutil.copytree(DATA / "booker" / "booker-opus-1", tmp_path / "booker-sol-1")
    with pytest.raises(ValueError, match="booker-sol-1 is not in the registry"):
        registry.label(BookerScore().read(unknown, ArmKind.BLIND))
