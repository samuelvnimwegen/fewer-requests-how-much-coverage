from dataclasses import replace

import pytest
from fake_arms import LIMITS, blind, tables
from fake_reading import rule

from lesstests.arms.handin import SizeLimits, SuiteSize
from lesstests.arms.reading import Count, ReadingRule, RunReading, Spread, SystemRules
from lesstests.arms.scoring import ArmKind
from lesstests.arms.verdict import Verdict

YES, NO = Verdict(True), Verdict(False)


def reading(valid: Verdict, keeps: Verdict, beats: Verdict, beats_limit: Verdict | None = None) -> RunReading:
    return RunReading(valid, keeps, beats, beats if beats_limit is None else beats_limit)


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


def test_ruling_three_uses_the_run_size() -> None:
    """Requirement: A one test run beats the best one test pick, the limit pick is no easier, a tie is a no."""
    small = blind("opus", 1, 6, 3, size=SuiteSize(1, 1, 40, 0))
    assert rule().read(small) == reading(YES, NO, YES, NO)
    tie = blind("opus", 1, 5, 2, size=SuiteSize(1, 1, 40, 0))
    assert rule().read(tie).beats == NO
    many = ReadingRule(SystemRules(SizeLimits(3, 50), 5), tables())
    full = blind("opus", 1, 9, 4, size=SuiteSize(1, 1, 40, 0), limits=None)
    assert many.read(full) == reading(YES, YES, YES, NO)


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
        ({"false_alarms": 0, "harmless": 8}, Verdict.pending("8 harmless changes measured, the design has 10")),
        ({"false_alarms": 0, "harmless": 11}, Verdict.pending("11 harmless changes measured, the design has 10")),
        ({"false_alarms": 2, "harmless": 10}, YES),
        ({"false_alarms": 3, "harmless": 11}, Verdict(False, "3 false alarms")),
        ({"false_alarms": 3, "harmless": 4}, Verdict(False, "3 false alarms")),
    ],
)
def test_false_alarms_need_every_harmless_change(changes: dict, valid: Verdict) -> None:
    """Requirement: Exactly the harmless changes of the design must be measured, and three alarms is a no anyway."""
    assert rule(harmless=10).valid(blind("opus", 1, 9, 4, **changes)) == valid


def test_ruling_one_reads_controls_without_limits() -> None:
    """Requirement: A measured old suite and a pasted suite keep, even outside the limits or under other limits."""
    rules = rule()
    old = rules.tables.score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    assert rules.read(old).valid == Verdict.pending("healthy runs not measured")
    old = replace(old, healthy_passed=5, healthy_runs=5, limits=SizeLimits(99, 999))
    assert rules.read(old) == reading(YES, YES, NO, YES)
    pasted = replace(old, name="pasted", kind=ArmKind.PASTED, size=SuiteSize(2, 2, 900, 3))
    assert rules.read(pasted).keeps == YES
    pick = rules.tables.score("random-1", ArmKind.RANDOM, ["t3", "t4"])
    assert rules.read(pick) == reading(Verdict.pending("healthy runs not measured"), NO, NO, NO)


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
    assert found.beats == found.beats_limit == found.keeps
    assert rule(complete=False).read(blind("opus", 1, 0, 0, healthy_passed=4)).keeps.value is False
    assert rule(complete=False).compare([blind("a", 1, 9, 4)], [blind("b", 1, 0, 0)]) == (
        "no clear difference (pending: kill table of answers is sampled)"
    )


def test_required_fault_sets_must_be_there_and_whole() -> None:
    """Requirement: A required set that is missing or holds fewer old catches than the design leaves keeps pending."""
    assert rule(required={"mutants": 9, "answers": 4}).read(blind("opus", 1, 9, 4)).keeps == YES
    missing = rule(required={"wrong_answers": 76}).read(blind("opus", 1, 9, 4))
    assert missing.keeps == Verdict.pending("required fault set wrong_answers is missing")
    short = rule(required={"mutants": 100}).read(blind("opus", 1, 9, 4))
    assert short.beats == Verdict.pending("mutants holds 9 old catches, the design asks 100")


def test_without_a_set_made_here_nothing_is_decided() -> None:
    """Requirement: With only public sets, keeps and beats stay pending."""
    rules = rule()
    only_public = ReadingRule(rules.rules, type(rules.tables)((rules.tables.tables[2],), rules.tables.pool))
    found = only_public.read(blind("opus", 1, 9, 4))
    wait = Verdict.pending("no fault set made here")
    assert found == reading(YES, wait, wait)
    verdict = only_public.compare([blind("a", 1, 0, 0)], [blind("b", 1, 0, 0)])
    assert verdict == "no clear difference (pending: no fault set made here)"


def test_design_numbers_per_system() -> None:
    """Requirement: Kit limits, healthy runs, harmless changes and required sets come from the design."""
    found = [SystemRules.of(s) for s in ("fastapi", "booker", "fineract")]
    assert [r.limits for r in found] == [SizeLimits(13, 222, 13), SizeLimits(9, 125, 9), SizeLimits(8, 242, 8)]
    assert [(r.healthy_runs, r.harmless) for r in found] == [(5, 10), (5, 0), (3, 0)]
    assert SystemRules.of("booker", SizeLimits(9, 125, 9, 140)) == found[1]
    with pytest.raises(ValueError, match="names no system petstore"):
        SystemRules.of("petstore", LIMITS)


def test_ruling_four_fastapi_decides_on_exactly_two_sets() -> None:
    """Requirement: By Ruling 4 the K24 guard list is no fault set, so FastAPI requires exactly mutants and answers."""
    assert SystemRules.of("fastapi").required == {"mutants": 100, "wrong_answers": 76}
    assert SystemRules.of("booker").required == {"mutants": 100}
    assert SystemRules.of("fineract").required == {"mutants": 30}


@pytest.mark.parametrize(
    ("system", "limits"),
    [("fastapi", SizeLimits(13, 222)), ("booker", SizeLimits(9, 125, 10)), ("fineract", SizeLimits(8, 242, 8, 120))],
)
def test_a_study_cannot_waive_the_kit_limits(system: str, limits: SizeLimits) -> None:
    """Requirement: Study limits that differ from the kit limits of the system are refused."""
    with pytest.raises(ValueError, match=f"differ from the kit limits .* of {system}"):
        SystemRules.of(system, limits)


def test_summary_per_model() -> None:
    """Requirement: Each model gets its counts of valid, keeps, beats and pending, and its spread per set."""
    runs = [blind("opus", 1, 9, 4), blind("opus", 2, 6, 2, healthy_passed=3), blind("sol", 1, 8, 3, healthy_runs=None)]
    opus, sol = rule().summarise(runs)
    assert (opus.model, opus.runs, opus.valid, opus.keeps, opus.beats, opus.pending) == ("opus", 2, 1, 1, 1, 0)
    assert opus.spread["mutants"] == Spread(6, 7.5, 9, 2)
    assert opus.spread["benchmark"] == Spread(0, 0, 0, 2)
    assert (sol.runs, sol.valid, sol.keeps, sol.pending) == (1, 0, 0, 1)


@pytest.mark.parametrize(
    ("left", "right", "verdict"),
    [
        ([(9, 4), (8, 4)], [(6, 2), (7, 3)], "differ: a above"),
        ([(5, 1)], [(6, 2), (7, 3)], "differ: b above"),
        ([(9, 1), (8, 4)], [(6, 2), (7, 3)], "no clear difference"),
        ([(9, 4)], [(6, 4)], "no clear difference"),
        ([], [(6, 4)], "no clear difference (pending: not enough scored runs)"),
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
    verdict = rule().compare([partial], [blind("b", 1, 0, 0)])
    assert verdict == "no clear difference (pending: not every run was fully measured on mutants)"


def test_the_kit_limit_on_cases_holds_when_the_study_names_none() -> None:
    """Requirement: The reviewer's FastAPI score with one method and 14 cases is not valid under the kit limits."""
    rules = ReadingRule(SystemRules.of("fastapi"), tables())
    size = SuiteSize(1, 14, 100, longest_line=80)
    score = blind("opus", 1, 9, 4, size=size, limits=rules.rules.limits, false_alarms=0, harmless=10)
    assert rules.valid(score) == Verdict(False, "over the limit of cases")
