import json
import shutil
from pathlib import Path

import pytest
from fake_arms import DATA, fineract_line, fineract_run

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


def test_fineract_score_counts_loose_catches_of_both_passes(tmp_path: Path) -> None:
    """Requirement: By Ruling 9 loose catches of both passes count, strict ones sit beside, errors stay unknown."""
    first = [
        fineract_line("O1"),
        fineract_line("O2", hit=False),
        fineract_line("O3", killed=False),
        fineract_line("O4", killed=False),
        fineract_line("O5", status="error", killed=False),
        fineract_line("O6", status="not_reached", killed=False),
    ]
    second = [fineract_line("O2", hit=False), fineract_line("O3"), *first[3:]]
    run = fineract_run(tmp_path, "fineract-astra-1", first, second, strict=2, loose=3)
    score = FineractScore().read(run, ArmKind.BLIND)
    assert score.caught == {"mutants": frozenset({"O1", "O2", "O3"})}
    assert score.strict == {"mutants": frozenset({"O1", "O3"})}
    assert score.missed == {"mutants": frozenset({"O4", "O6"})}
    assert score.size == SuiteSize(7, 8, 199, 0, kit_passed=True)
    assert (score.healthy_passed, score.healthy_runs, score.harmless, score.waiting) == (3, 3, None, None)


def test_fineract_size_keeps_long_lines_and_the_kit_verdict(tmp_path: Path) -> None:
    """Requirement: Long lines and a failed kit size check come from what the kit size script printed."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1")], size_pass=False)
    size = run / "score.x1" / "size.txt"
    size.write_text(size.read_text() + "Line 9 has 151 characters.\nLine 12 has 145 characters.\n")
    assert FineractScore().read(run, ArmKind.BLIND).size == SuiteSize(7, 8, 199, 2, 151, kit_passed=False)
    size.write_text("Place only LoanDisbursementDetailsSmallTest.java in the suite folder.\n")
    assert FineractScore().read(run, ArmKind.BLIND).size == SuiteSize(None, kit_passed=False)


@pytest.mark.parametrize(
    ("summary", "waiting"),
    [
        (None, "run not scored yet"),
        ({"state": "incomplete"}, "the scoring attempt ended without a score"),
        ({"state": "odd"}, "the scorer says odd"),
    ],
)
def test_fineract_run_not_scored_says_why(tmp_path: Path, summary: dict | None, waiting: str) -> None:
    """Requirement: A run with no summary, or with an attempt that ended without a score, says which it is."""
    run = fineract_run(tmp_path, "fineract-sol-2", [fineract_line("O1")])
    path = run / "fineract-summary.json"
    if summary is None:
        path.unlink()
    else:
        path.write_text(json.dumps({**json.loads(path.read_text()), **summary}))
    score = FineractScore().read(run, ArmKind.BLIND)
    assert (score.size, score.caught, score.missed, score.healthy_runs) == (SuiteSize(None), {}, {}, None)
    assert score.waiting == waiting


def test_fineract_failed_healthy_runs_keep_size_and_health(tmp_path: Path) -> None:
    """Requirement: A run whose healthy gate failed keeps its size and healthy runs, and has no mutant count."""
    run = fineract_run(tmp_path, "fineract-sol-2", [], state="healthy failed", healthy_passes=2)
    (run / "score.x1" / "first" / "healthy-2.jsonl").write_text('{"verdict": "passed"}\n{"verdict": "failed"}\n')
    score = FineractScore().read(run, ArmKind.BLIND)
    assert score.size == SuiteSize(7, 8, 199, 0, kit_passed=True)
    assert (score.healthy_passed, score.healthy_runs, score.caught, score.missed, score.waiting) == (2, 3, {}, {}, None)


@pytest.mark.parametrize(
    ("first", "summary", "message"),
    [
        ([fineract_line("O1")], {"run": "fineract-sol-1"}, "is the summary of fineract-sol-1"),
        ([fineract_line("O1")], {"strict": 2}, "1 strict and 1 loose catches"),
        ([fineract_line("O1")], {"healthy_passes": 2}, "holds 3 passed healthy runs"),
        ([fineract_line("O1")], {"denominator": 2}, "holds 1 lines on 1 mutants, not 2"),
        ([fineract_line("O1")] * 2, {"denominator": 2}, "holds 2 lines on 1 mutants, not 2"),
        ([fineract_line("O1", killed=False)], {"strict": 0, "loose": 0}, "does not hold the 1 strict misses"),
    ],
)
def test_fineract_summary_must_match_its_run_and_evidence(
    tmp_path: Path, first: list[dict], summary: dict, message: str
) -> None:
    """Requirement: A foreign summary, counts the evidence does not hold, or a lost log of either pass fail clearly."""
    run = fineract_run(tmp_path, "fineract-opus-1", first, **summary)
    with pytest.raises(ValueError, match=message):
        FineractScore().read(run, ArmKind.BLIND)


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


def test_registry_marks_a_run_collected_at_the_limit(tmp_path: Path) -> None:
    """Requirement: By Ruling 7 a run the registry calls collected-no-done carries a note."""
    rows = (DATA / "REGISTRY.tsv").read_text()
    row = "fineract-neon-1\tmain\tfineract\tneon\t1\tdid not\t2026-12-11T11:08:54+00:00\t\tcollected-no-done\n"
    (tmp_path / "REGISTRY.tsv").write_text(rows + row)
    registry = Registry.load(tmp_path / "REGISTRY.tsv")
    run = fineract_run(tmp_path, "fineract-neon-1", [fineract_line("O1")])
    labelled = registry.label(FineractScore().read(run, ArmKind.BLIND))
    assert (labelled.level, labelled.note) == (BlindLevel.DID_NOT, "collected at the limit, one pass")
    booker = registry.label(BookerScore().read(DATA / "booker" / "booker-opus-1", ArmKind.BLIND))
    assert booker.note is None
