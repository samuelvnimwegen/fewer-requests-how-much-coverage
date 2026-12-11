from dataclasses import replace

import pytest
from fake_arms import LIMITS, blind, tables

from lesstests.arms.handin import SizeLimits, SuiteSize
from lesstests.arms.reading import ReadingRule, RunReading, Tri
from lesstests.arms.scoring import ArmKind


def rule(public: bool = True) -> ReadingRule:
    return ReadingRule(LIMITS, tables(public))


@pytest.mark.parametrize(
    ("values", "joined"),
    [([True, True], True), ([True, None], None), ([None, False], False), ([], True)],
)
def test_tri_joins_unknowns(values: list[bool | None], joined: bool | None) -> None:
    """Requirement: Unknown stays unknown unless something is already false."""
    assert Tri.all(values) is joined


@pytest.mark.parametrize(
    ("mutants", "answers", "reading"),
    [
        (9, 4, RunReading(True, True, True)),
        (8, 4, RunReading(True, False, False)),
        (9, 3, RunReading(True, False, False)),
        (0, 0, RunReading(True, False, False)),
    ],
)
def test_keeps_and_beats(mutants: int, answers: int, reading: RunReading) -> None:
    """Requirement: Keeps needs 95 of 100 old catches on every set made here, beats needs more than the best pick."""
    assert rule().read(blind("opus", 1, mutants, answers)) == reading


def test_keeps_without_beating() -> None:
    """Requirement: Keeping and beating a pick are separate verdicts."""
    many = ReadingRule(SizeLimits(3, 50), tables())
    score = blind("opus", 1, 9, 4, size=SuiteSize(3, 40, 90), limits=None)
    assert many.read(score) == RunReading(True, True, False)


def test_public_sets_never_decide() -> None:
    """Requirement: A run that misses every public fault still keeps, and the public count is still shown."""
    score = blind("opus", 1, 9, 4)
    assert score.caught["benchmark"] == frozenset()
    assert rule().read(score).keeps is True
    public = rule().tables.tables[2]
    assert rule().count(blind("opus", 1, 9, 4, caught={**score.caught, "benchmark": frozenset({"b1"})}), public) == 1


@pytest.mark.parametrize(
    ("changes", "valid"),
    [
        ({"healthy_passed": 4}, False),
        ({"healthy_passed": None, "healthy_runs": None}, None),
        ({"healthy_passed": 0, "healthy_runs": 0}, False),
        ({"size": SuiteSize(3, 40, 90)}, False),
        ({"size": SuiteSize(2, 40, 141)}, False),
        ({"false_alarms": 2, "harmless": 10}, True),
        ({"false_alarms": 3, "harmless": 10}, False),
        ({"false_alarms": None, "harmless": 10}, None),
    ],
)
def test_valid(changes: dict, valid: bool | None) -> None:
    """Requirement: Valid needs the limits, every healthy run and at most two false alarms."""
    reading = rule().read(blind("opus", 1, 9, 4, **changes))
    assert reading.valid is valid
    assert reading.keeps is (valid if valid is not True else True)


def test_other_limits_are_refused() -> None:
    """Requirement: A run made under other limits cannot be read against this system."""
    with pytest.raises(ValueError, match="was made under"):
        rule().read(blind("opus", 1, 9, 4, limits=SizeLimits(5, 50)))


def test_null_case_of_the_rule() -> None:
    """Requirement: The old suite keeps only with the limits waived. A random pick neither keeps nor beats a pick."""
    rules = rule()
    old = rules.tables.score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    assert rules.read(old, waive_limits=True).valid is None
    old = replace(old, healthy_passed=5, healthy_runs=5)
    assert rules.read(old).keeps is False
    assert rules.read(old, waive_limits=True) == RunReading(True, True, False)
    pick = rules.tables.score("random-1", ArmKind.RANDOM, ["t3", "t4"])
    assert rules.read(pick) == RunReading(None, False, False)


def test_without_a_set_made_here_nothing_is_decided() -> None:
    """Requirement: With only public sets, keeps and beats stay unknown."""
    rules = rule()
    only_public = ReadingRule(LIMITS, type(rules.tables)((rules.tables.tables[2],), rules.tables.pool))
    assert only_public.read(blind("opus", 1, 9, 4)) == RunReading(True, None, None)
    assert only_public.compare([blind("a", 1, 0, 0)], [blind("b", 1, 0, 0)]) == "no fault set made here"


def test_summary_per_model() -> None:
    """Requirement: Each model gets its counts of valid, keeps and beats, and lowest, middle and highest per set."""
    runs = [blind("opus", 1, 9, 4), blind("opus", 2, 6, 2, healthy_passed=3), blind("sol", 1, 8, 3)]
    opus, sol = rule().summarise(runs)
    assert (opus.model, opus.runs, opus.valid, opus.keeps, opus.beats) == ("opus", 2, 1, 1, 1)
    assert opus.spread["mutants"] == (6, 7.5, 9)
    assert opus.spread["benchmark"] == (0, 0, 0)
    assert (sol.runs, sol.valid, sol.keeps) == (1, 1, 0)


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


def test_model_against_model_needs_every_set() -> None:
    """Requirement: A run not scored on a set made here leaves the comparison open."""
    partial = blind("a", 1, 9, 4, caught={"mutants": frozenset({"m0"})})
    assert rule().compare([partial], [blind("b", 1, 0, 0)]) == "not every run was scored on answers"
