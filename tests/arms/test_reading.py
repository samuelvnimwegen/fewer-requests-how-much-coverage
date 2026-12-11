from dataclasses import replace

import pytest
from fake_arms import LIMITS, blind, rule, tables

from lesstests.arms.handin import SizeLimits, SuiteSize
from lesstests.arms.reading import Count, ReadingRule, RunReading, SystemRules
from lesstests.arms.scoring import ArmKind
from lesstests.arms.verdict import Verdict

YES, NO = Verdict(True), Verdict(False)


def reading(valid: Verdict, keeps: Verdict, beats: Verdict) -> RunReading:
    return RunReading(valid, keeps, beats)


@pytest.mark.parametrize(
    ("verdicts", "joined"),
    [
        ([YES, YES], YES),
        ([YES, Verdict.pending("x")], Verdict.pending("x")),
        ([Verdict.pending("x"), NO], NO),
        ([], YES),
    ],
)
def test_verdicts_join(verdicts: list[Verdict], joined: Verdict) -> None:
    """Requirement: Pending stays pending with its reason unless something is already no."""
    assert Verdict.all(verdicts) == joined


def test_bound_decides_only_when_the_evidence_does() -> None:
    """Requirement: Yes needs the low end, no needs the high end to miss, everything between is pending."""
    assert Verdict.bound(5, 9, 5, "r") == YES
    assert Verdict.bound(3, 4, 5, "r") == NO
    assert Verdict.bound(3, 5, 5, "r") == Verdict.pending("r")
    assert Verdict.pending("r").word == "pending: r"


@pytest.mark.parametrize(
    ("mutants", "answers", "expected"),
    [
        (9, 4, (YES, YES, YES)),
        (8, 4, (YES, NO, NO)),
        (9, 3, (YES, NO, NO)),
        (0, 0, (YES, NO, NO)),
    ],
)
def test_keeps_and_beats(mutants: int, answers: int, expected: tuple[Verdict, ...]) -> None:
    """Requirement: Keeps needs 95 of 100 old catches on every set made here, beats needs more than the best pick."""
    assert rule().read(blind("opus", 1, mutants, answers)) == reading(*expected)


def test_best_pick_has_the_contest_size() -> None:
    """Requirement: A run under the limit is compared with the best pick at the limit, not at its own size."""
    small = blind("opus", 1, 9, 4, size=SuiteSize(1, 1, 40, 0))
    assert rule().read(small).beats == YES
    many = ReadingRule(SystemRules(SizeLimits(3, 50), 5), tables())
    assert many.read(replace(small, limits=None)) == reading(YES, YES, NO)


def test_public_sets_never_decide() -> None:
    """Requirement: A run that misses every public fault still keeps, and the public count is still shown."""
    score = blind("opus", 1, 9, 4)
    assert rule().read(score).keeps == YES
    public = rule().tables.tables[2]
    assert rule().count(score, public) == Count(0, 0)


@pytest.mark.parametrize(
    ("changes", "valid"),
    [
        ({"healthy_passed": 4}, Verdict(False, "1 healthy runs failed")),
        ({"healthy_passed": None, "healthy_runs": None}, Verdict.pending("healthy runs not measured")),
        ({"healthy_passed": 1, "healthy_runs": 1}, Verdict.pending("only 1 of 5 healthy runs measured")),
        ({"healthy_passed": 0, "healthy_runs": 0}, Verdict.pending("only 0 of 5 healthy runs measured")),
        ({"size": SuiteSize(3, 3, 40, 0)}, Verdict(False, "over the limit of tests")),
        ({"size": SuiteSize(2, 2, 40, 1)}, Verdict(False, "over the limit of lines over 140 characters")),
        ({"limits": SizeLimits(5, 50)}, Verdict(False, f"made under {SizeLimits(5, 50)}")),
    ],
)
def test_valid(changes: dict, valid: Verdict) -> None:
    """Requirement: Valid needs the limits and every healthy run the design asks for, measured and passed."""
    found = rule().read(blind("opus", 1, 9, 4, **changes))
    assert found.valid == valid
    assert found.keeps == valid


@pytest.mark.parametrize(
    ("changes", "valid"),
    [
        ({}, Verdict.pending("harmless changes not measured")),
        ({"false_alarms": 0, "harmless": 1}, Verdict.pending("only 1 of 10 harmless changes measured")),
        ({"false_alarms": 2, "harmless": 10}, YES),
        ({"false_alarms": 3, "harmless": 4}, NO),
    ],
)
def test_false_alarms_need_every_harmless_change(changes: dict, valid: Verdict) -> None:
    """Requirement: Where the design has ten harmless changes, fewer measured ones never read as quiet."""
    assert rule(harmless=10).valid(blind("opus", 1, 9, 4, **changes)) == valid


def test_ruling_one_reads_controls_without_limits() -> None:
    """Requirement: A measured old suite and a pasted suite keep, even outside the limits or under other limits."""
    rules = rule()
    old = rules.tables.score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    assert rules.read(old).valid == Verdict.pending("healthy runs not measured")
    old = replace(old, healthy_passed=5, healthy_runs=5, limits=SizeLimits(99, 999))
    assert rules.read(old) == reading(YES, YES, YES)
    pasted = replace(old, name="pasted", kind=ArmKind.PASTED, size=SuiteSize(2, 2, 900, 3))
    assert rules.read(pasted).keeps == YES
    pick = rules.tables.score("random-1", ArmKind.RANDOM, ["t3", "t4"])
    assert rules.read(pick) == reading(Verdict.pending("healthy runs not measured"), NO, NO)


def test_unmeasured_faults_leave_keeps_pending() -> None:
    """Requirement: A run with faults not measured keeps or beats only when the measured catches decide it."""
    score = blind("opus", 1, 9, 4)
    none = frozenset()
    gap = replace(score, missed={**score.missed, "answers": none}, caught={**score.caught, "answers": none})
    assert rule().count(gap, rule().tables.tables[1]) == Count(0, 4)
    assert rule().read(gap).keeps == Verdict.pending("4 faults of answers not measured")
    short = replace(score, missed={**score.missed, "mutants": none}, caught={**score.caught, "mutants": none})
    assert rule().read(short).keeps == Verdict.pending("9 faults of mutants not measured")
    assert rule().read(replace(short, missed={**short.missed, "mutants": frozenset({"m0"})})).keeps == NO


def test_sampled_kill_tables_cannot_decide() -> None:
    """Requirement: With a sampled kill table of a set made here, keeps and beats stay pending."""
    found = rule(complete=False).read(blind("opus", 1, 9, 4))
    assert found.keeps == Verdict.pending("kill table of answers is sampled")
    assert found.beats == found.keeps
    assert rule(complete=False).read(blind("opus", 1, 0, 0)).keeps == NO


def test_without_a_set_made_here_nothing_is_decided() -> None:
    """Requirement: With only public sets, keeps and beats stay pending."""
    rules = rule()
    only_public = ReadingRule(rules.rules, type(rules.tables)((rules.tables.tables[2],), rules.tables.pool))
    found = only_public.read(blind("opus", 1, 9, 4))
    assert found == reading(YES, Verdict.pending("no fault set made here"), Verdict.pending("no fault set made here"))
    assert only_public.compare([blind("a", 1, 0, 0)], [blind("b", 1, 0, 0)]) == "no fault set made here"


def test_design_numbers_per_system() -> None:
    """Requirement: FastAPI asks five healthy runs and ten harmless changes, Booker five and none, Fineract three."""
    assert [SystemRules.of(s, LIMITS).healthy_runs for s in ("fastapi", "booker", "fineract")] == [5, 5, 3]
    assert [SystemRules.of(s, LIMITS).harmless for s in ("fastapi", "booker", "fineract")] == [10, 0, 0]
    with pytest.raises(ValueError, match="no healthy runs for petstore"):
        SystemRules.of("petstore", LIMITS)


def test_summary_per_model() -> None:
    """Requirement: Each model gets its counts of valid, keeps, beats and pending, and its spread per set."""
    runs = [blind("opus", 1, 9, 4), blind("opus", 2, 6, 2, healthy_passed=3), blind("sol", 1, 8, 3, healthy_runs=None)]
    opus, sol = rule().summarise(runs)
    assert (opus.model, opus.runs, opus.valid, opus.keeps, opus.beats, opus.pending) == ("opus", 2, 1, 1, 1, 0)
    assert opus.spread["mutants"] == (6, 7.5, 9)
    assert opus.spread["benchmark"] == (0, 0, 0)
    assert (sol.runs, sol.valid, sol.keeps, sol.pending) == (1, 0, 0, 1)


@pytest.mark.parametrize(
    ("left", "right", "verdict"),
    [
        ([(9, 4), (8, 4)], [(6, 2), (7, 3)], "differ: a above"),
        ([(5, 1)], [(6, 2), (7, 3)], "differ: b above"),
        ([(9, 1), (8, 4)], [(6, 2), (7, 3)], "no clear difference"),
        ([(9, 4)], [(6, 4)], "no clear difference"),
        ([], [(6, 4)], "not enough scored runs"),
    ],
)
def test_model_against_model(left: list, right: list, verdict: str) -> None:
    """Requirement: Two models differ only when every run of one is above every run of the other on every set."""
    a = [blind("a", i, m, w) for i, (m, w) in enumerate(left)]
    b = [blind("b", i, m, w) for i, (m, w) in enumerate(right)]
    assert rule().compare(a, b) == verdict


def test_model_against_model_waits_for_every_fault() -> None:
    """Requirement: A run not scored, or not fully measured, on a set made here leaves the comparison pending."""
    partial = blind("a", 1, 9, 4, caught={"mutants": frozenset({"m0"})})
    assert rule().compare([partial], [blind("b", 1, 0, 0)]) == "pending: not every run was fully measured on mutants"
