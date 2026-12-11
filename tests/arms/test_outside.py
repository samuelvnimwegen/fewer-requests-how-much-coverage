import json
import shutil
from pathlib import Path

import pytest
from fake_arms import DATA, fineract_line, fineract_run

from lesstests.arms.handin import BlindLevel, SuiteSize
from lesstests.arms.outside import BookerScore, FastApiScore, FineractScore, Registry
from lesstests.arms.scoring import ArmKind, ArmScore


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
    (folder / "score.json").write_text(json.dumps({"name": "fastapi-opus-1", "size": None, "sets": sets}))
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


def test_a_score_must_name_its_own_folder(tmp_path: Path) -> None:
    """Requirement: A score copied or linked under another folder name is refused, so it cannot pose as another run."""
    shutil.copytree(DATA / "booker" / "booker-opus-1", tmp_path / "booker-astra-1")
    with pytest.raises(ValueError, match="SUMMARY.json is the summary of 'booker-opus-1', not booker-astra-1"):
        BookerScore().read(tmp_path / "booker-astra-1", ArmKind.BLIND)
    shutil.copytree(DATA / "fastapi" / "standin-scorer-1", tmp_path / "fastapi-opus-1")
    with pytest.raises(ValueError, match="score.json is the score of 'standin-scorer-1', not of fastapi-opus-1"):
        FastApiScore().read(tmp_path / "fastapi-opus-1", ArmKind.BLIND)


def read_fineract(run: Path, *ids: str) -> ArmScore:
    """Read a Fineract run against a study that rules `ids`, or only O1.

    Returns:
        The score.
    """
    return FineractScore().read(run, ArmKind.BLIND, {"mutants": frozenset(ids or ("O1",))})


def test_fineract_score_counts_loose_catches_of_both_passes(tmp_path: Path) -> None:
    """Requirement: By Ruling 9 loose catches of both passes count once, strict ones sit beside, errors stay unknown."""
    first = [
        fineract_line("O1"),
        fineract_line("O2", hit=False),
        fineract_line("O3", killed=False),
        fineract_line("O4", hit=False),
        fineract_line("O5", killed=False),
        fineract_line("O6", status="error", killed=False),
        fineract_line("O7", status="not_reached", killed=False),
        fineract_line("O8", hit=False, earlier_hit=True),
        fineract_line("O9", hit=False),
    ]

    # O2 and O9 are loose catches of the first pass only, O3 of the second only, and O4 of both. Strict reads the
    # last attempt, so O8 is a strict catch only in the second look.
    second = [
        fineract_line("O2", status="error", killed=False),
        fineract_line("O3", hit=False),
        fineract_line("O4", hit=False),
        *first[4:7],
        fineract_line("O8", earlier_hit=False),
        fineract_line("O9", killed=False),
    ]
    run = fineract_run(tmp_path, "fineract-astra-1", first, second, first_strict=1, first_loose=5, strict=2, loose=6)
    score = read_fineract(run, *(f"O{i}" for i in range(1, 10)))
    assert score.caught == {"mutants": frozenset({"O1", "O2", "O3", "O4", "O8", "O9"})}
    assert score.strict == {"mutants": frozenset({"O1", "O8"})}
    assert score.missed == {"mutants": frozenset({"O5", "O7"})}

    # O2 is a loose catch whose strict retry ended in an error, so only its strict result is not known.
    assert score.strict_unknown == {"mutants": frozenset({"O2", "O6"})}
    assert score.size == SuiteSize(7, 8, 199, 0, kit_passed=True)
    assert (score.healthy_passed, score.healthy_runs, score.harmless, score.waiting) == (3, 3, None, None)


def test_fineract_size_keeps_long_lines_and_the_kit_verdict(tmp_path: Path) -> None:
    """Requirement: Long lines and a failed kit size check come from what the kit size script printed."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1")], size_pass=False)
    size = run / "score.x1" / "size.txt"
    size.write_text(size.read_text() + "Line 9 has 151 characters.\nLine 12 has 145 characters.\n")
    assert read_fineract(run).size == SuiteSize(7, 8, 199, 2, 151, kit_passed=False)
    size.write_text("Place only LoanDisbursementDetailsSmallTest.java in the suite folder.\n")
    assert read_fineract(run).size == SuiteSize(None, kit_passed=False)


@pytest.mark.parametrize(
    ("summary", "waiting"), [(None, FineractScore.MISSING), ({"state": "incomplete"}, FineractScore.INCOMPLETE)]
)
def test_fineract_run_not_scored_says_why(tmp_path: Path, summary: dict | None, waiting: str) -> None:
    """Requirement: Only a run without a summary waits for a score. An attempt that ended without one says so."""
    run = fineract_run(tmp_path, "fineract-sol-2", [fineract_line("O1")], **(summary or {}))
    shutil.rmtree(run / "score.x1" / "first")
    (run / "score.x1" / "size.txt").unlink()
    if summary is None:
        (run / "fineract-summary.json").unlink()
    score = read_fineract(run)
    assert (score.size, score.caught, score.missed, score.healthy_runs) == (SuiteSize(None), {}, {}, None)
    assert score.waiting == waiting


def edit_summary(folder: Path, copy: bool, drop: str, changes: dict) -> None:
    """Change the published summary of a run, and its copy in the evidence folder unless `copy` is False."""
    for path in [folder / "fineract-summary.json", *([folder / "score.x1" / "summary.json"] if copy else [])]:
        summary = {name: value for name, value in json.loads(path.read_text()).items() if name != drop}
        path.write_text(json.dumps(summary | changes))


@pytest.mark.parametrize(
    ("drop", "changes", "copy", "message"),
    [
        ("state", {}, True, "has the state None, not one of incomplete, healthy failed, scored"),
        ("", {"state": "odd"}, True, "has the state 'odd'"),
        ("", {"state": "incomplete", "run": "fineract-astra-1"}, True, "is the summary of 'fineract-astra-1', not of"),
        ("", {"state": "incomplete"}, False, "score.x1/summary.json is not the same as"),
        ("", {"evidence": "../fineract-astra-1/score.x1"}, True, "names '../fineract-astra-1/score.x1', which is no"),
        ("evidence", {}, True, "names None, which is no evidence folder of the run"),
        ("", {"healthy_passes": "3"}, True, "has no int healthy_passes, it has '3'"),
        ("", {"size_pass": None}, True, "has no bool size_pass"),
        ("", {"strict": True}, True, "has no int strict, it has True"),
        ("first_loose", {}, True, "has no int first_loose"),
        ("", {"first_loose": 2}, True, "holds 1 first strict, 1 first loose, 1 strict, 1 loose catches, unlike"),
    ],
)
def test_fineract_summary_fields_must_be_known(
    tmp_path: Path, drop: str, changes: dict, copy: bool, message: str
) -> None:
    """Requirement: A summary without a known state, of another run, or with a field missing or odd stops the read."""
    run = fineract_run(tmp_path, "fineract-sol-2", [fineract_line("O1")])
    edit_summary(run, copy, drop, changes)
    with pytest.raises(ValueError, match=message):
        read_fineract(run)


@pytest.mark.parametrize(("text", "message"), [("{", "is not JSON"), ("[1]", "is the summary of \\[1\\], not of")])
def test_fineract_summary_must_be_a_json_object(tmp_path: Path, text: str, message: str) -> None:
    """Requirement: A summary that is not JSON or not an object stops the read with its path."""
    run = fineract_run(tmp_path, "fineract-sol-2", [fineract_line("O1")])
    (run / "fineract-summary.json").write_text(text)
    with pytest.raises(ValueError, match=message):
        read_fineract(run)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ({**fineract_line("O1"), "status": "odd"}, "a kill line the K5 engine does not write"),
        ({**fineract_line("O1"), "killers": "Small.t1"}, "a kill line the K5 engine does not write"),
        ({**fineract_line("O1"), "attempts": [{"tests": [{"verdict": "failed"}]}]}, "the K5 engine does not write"),
        ({**fineract_line("O1"), "attempts": [{}]}, "a kill line the K5 engine does not write"),
        ({key: value for key, value in fineract_line("O1").items() if key != "id"}, "the K5 engine does not write"),
        ("not a line", "has a line that is not JSON"),
        ([1], "has a line that is not a JSON object"),
    ],
)
def test_fineract_kill_lines_must_have_the_engine_shape(tmp_path: Path, line: object, message: str) -> None:
    """Requirement: A kill line with an unknown status or a field missing or of the wrong type stops the read."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1")])
    text = line if isinstance(line, str) else json.dumps(line)
    (run / "score.x1" / "first" / "kills.jsonl").write_text(text + "\n")
    with pytest.raises(ValueError, match=message):
        read_fineract(run)


def test_fineract_needs_its_size_output_and_healthy_verdicts(tmp_path: Path) -> None:
    """Requirement: A lost size output or a healthy row without a verdict stops the read, not reads as unknown."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1")])
    (run / "score.x1" / "first" / "healthy-2.jsonl").write_text('{"verdict": 1}\n')
    with pytest.raises(ValueError, match="has a healthy row without a verdict"):
        read_fineract(run)
    (run / "score.x1" / "size.txt").unlink()
    with pytest.raises(ValueError, match="size.txt is missing"):
        read_fineract(run)


def failed_healthy_run(root: Path) -> Path:
    """A run whose second healthy run failed, so the scorer stopped before the mutants.

    Returns:
        The run folder.
    """
    run = fineract_run(root, "fineract-sol-2", [], state="healthy failed", healthy_passes=2)
    (run / "score.x1" / "first" / "healthy-2.jsonl").write_text('{"verdict": "passed"}\n{"verdict": "failed"}\n')
    return run


def test_fineract_failed_healthy_runs_keep_size_and_health(tmp_path: Path) -> None:
    """Requirement: A run whose healthy gate failed keeps its size and healthy runs, and has no mutant count."""
    score = read_fineract(failed_healthy_run(tmp_path))
    assert score.size == SuiteSize(7, 8, 199, 0, kit_passed=True)
    assert (score.healthy_passed, score.healthy_runs, score.caught, score.missed, score.waiting) == (2, 3, {}, {}, None)


@pytest.mark.parametrize("log", ["healthy-2.jsonl", "healthy-3.jsonl"])
def test_fineract_needs_every_healthy_log(tmp_path: Path, log: str) -> None:
    """Requirement: Losing the failed or a passing healthy log of a failed gate stops the read, not just its count."""
    run = failed_healthy_run(tmp_path)
    (run / "score.x1" / "first" / log).unlink()
    with pytest.raises(ValueError, match=f"lacks the healthy logs {log}"):
        read_fineract(run)


@pytest.mark.parametrize(
    ("first", "summary", "message"),
    [
        ([fineract_line("O1")], {"run": "fineract-sol-1"}, "summary of 'fineract-sol-1', not of fineract-opus-1"),
        ([fineract_line("O1")], {"strict": 2}, "1 first strict, 1 first loose, 1 strict, 1 loose catches"),
        ([fineract_line("O1")], {"healthy_passes": 2}, "holds 3 passed healthy runs"),
        ([fineract_line("O1")], {"denominator": 2}, "counts 2 mutants, the study rules 1"),
        ([fineract_line("O1")] * 2, {"denominator": 1}, "holds 2 lines on 1 mutants, not the ruled list"),
        ([fineract_line("O9")], {}, "holds 1 lines on 1 mutants, not the ruled list"),
        ([fineract_line("O1", killed=False)], {"strict": 0, "loose": 0}, "does not hold the 1 strict misses"),
    ],
)
def test_fineract_summary_must_match_its_run_and_evidence(
    tmp_path: Path, first: list[dict], summary: dict, message: str
) -> None:
    """Requirement: A foreign summary or mutant, counts the evidence lacks, or a lost second log fail clearly."""
    run = fineract_run(tmp_path, "fineract-opus-1", first, **summary)
    with pytest.raises(ValueError, match=message):
        read_fineract(run)


def test_fineract_refuses_a_foreign_mutant_with_the_same_counts(tmp_path: Path) -> None:
    """Requirement: A strict catch swapped for a mutant the study does not rule fails, though every count holds."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1"), fineract_line("X9")], strict=2, loose=2)
    with pytest.raises(ValueError, match="not the ruled list"):
        read_fineract(run, "O1", "O2")
    with pytest.raises(ValueError, match="needs the fault set mutants"):
        FineractScore().read(run, ArmKind.BLIND)


def test_fineract_needs_its_first_log(tmp_path: Path) -> None:
    """Requirement: A lost first pass log stops the read."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1")])
    (run / "score.x1" / "first" / "kills.jsonl").unlink()
    with pytest.raises(ValueError, match="first holds 0 lines on 0 mutants"):
        read_fineract(run)


@pytest.mark.parametrize(("state", "passes"), [("scored", 2), ("healthy failed", 3)])
def test_fineract_healthy_logs_must_agree_with_the_state(tmp_path: Path, state: str, passes: int) -> None:
    """Requirement: A score with a failed healthy run, or a failed gate whose three runs passed, fails clearly."""
    run = fineract_run(tmp_path, "fineract-opus-1", [fineract_line("O1")], state=state, healthy_passes=passes)
    if passes == 2:
        (run / "score.x1" / "first" / "healthy-1.jsonl").write_text('{"verdict": "failed"}\n')
    with pytest.raises(ValueError, match=f"holds {passes} passed healthy runs, unlike .* that says {state}"):
        read_fineract(run)


def test_registry_finds_blind_runs_and_checks_what_an_entry_repeats() -> None:
    """Requirement: The real registry gives a run its model, run number and level, and an entry may only repeat them."""
    registry = Registry.load(DATA / "REGISTRY.tsv")
    score = BookerScore().read(DATA / "booker" / "booker-opus-1", ArmKind.BLIND)
    found = registry.find("booker-opus-1", "booker")
    assert found is not None and registry.find("booker-sol-1", "booker") is None
    with pytest.raises(ValueError, match="booker-opus-1: the registry has a booker run, the study is of fineract"):
        registry.find("booker-opus-1", "fineract")
    labelled = found.label(score)
    assert (labelled.model, labelled.run, labelled.level) == ("opus", 1, BlindLevel.COULD_NOT)
    found.check({"path": "x", "kind": "blind rewrite", "model": "OPUS", "run": 1})
    for field, value, known in (("kind", "pasted suite", "blind rewrite"), ("model", "sol", "opus"), ("run", 2, 1)):
        with pytest.raises(ValueError, match=f"booker-opus-1, field {field}: the registry gives {known!r}, not"):
            found.check({field: value})


def test_registry_marks_a_run_collected_at_the_limit(tmp_path: Path) -> None:
    """Requirement: By Ruling 7 a run the registry calls collected-no-done carries a note."""
    rows = (DATA / "REGISTRY.tsv").read_text()
    row = "fineract-neon-1\tmain\tfineract\tneon\t1\tdid not\t2026-12-11T11:08:54+00:00\t\tcollected-no-done\n"
    (tmp_path / "REGISTRY.tsv").write_text(rows + row)
    registry = Registry.load(tmp_path / "REGISTRY.tsv")
    run = fineract_run(tmp_path, "fineract-neon-1", [fineract_line("O1")])
    found = registry.find("fineract-neon-1", "fineract")
    assert found is not None
    labelled = found.label(read_fineract(run))
    assert (labelled.level, labelled.note) == (BlindLevel.DID_NOT, "collected at the limit, one pass")
    assert getattr(registry.find("booker-opus-1", "booker"), "note", "missing") is None
