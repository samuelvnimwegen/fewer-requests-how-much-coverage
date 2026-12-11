from dataclasses import replace

import pytest
from fake_arms import LIMITS, blind, rule, tables

from lesstests.arms.handin import BlindLevel, SizeLimits, SuiteSize
from lesstests.arms.reading import ReadingRule, SystemRules
from lesstests.arms.scoring import ArmKind, KillTables
from lesstests.arms.table import ArmTable


def make_table() -> ArmTable:
    kills = tables()
    old = kills.score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    controls = [
        replace(old, healthy_passed=5, healthy_runs=5, size=SuiteSize(4, 4, 900, 0), limits=SizeLimits(99, 999)),
        kills.score("selected-50-0", ArmKind.REDUCE, ["t1", "t2"]),
    ]
    runs = [
        blind("opus", 1, 9, 4),
        blind("opus", 2, 9, 4),
        blind("neon", 1, 6, 2, level=BlindLevel.DID_NOT, false_alarms=1, harmless=10),
    ]
    return ArmTable("petstore", rule(), [*controls, *runs])


def rows(text: str) -> dict[str, list[str]]:
    return {line.split(" | ")[0][2:]: line.split(" | ") for line in text.splitlines() if line.startswith("| ")}


def test_blind_rows_sit_next_to_the_controls() -> None:
    """Requirement: One table holds controls and blind runs, with the level and the origin of each fault set."""
    text = make_table().markdown(picks=20, seed=1)
    header = next(line for line in text.splitlines() if line.startswith("| Arm |"))
    assert "mutants of 9 (made here)" in header
    assert "answers of 4 (made here)" in header
    assert "benchmark of 2 (public)" in header
    assert header.endswith("| Beats the best pick of 2 |")
    found = rows(text)
    assert found["selected-50-0"][1] == "reduce"
    assert found["petstore-opus-1"][1:8] == ["blind rewrite", "could not", "2", "2", "40", "5 of 5", "9"]
    assert found["petstore-opus-1"][-3:] == ["yes", "yes", "yes |"]
    assert found["petstore-neon-1"][2] == "did not"
    assert "1 of 10" in found["petstore-neon-1"]


def test_ruling_one_is_in_the_main_columns() -> None:
    """Requirement: A measured old suite outside the limits reads valid and keeps, with the ruling under the table."""
    text = make_table().markdown(picks=20, seed=1)
    assert rows(text)["old suite"][-3:] == ["yes", "yes", "yes |"]
    assert ArmTable.RULING in text
    assert "limits waived" not in text


def test_pending_shows_its_reason() -> None:
    """Requirement: A verdict without evidence prints pending and why."""
    text = make_table().markdown(picks=20, seed=1)
    assert rows(text)["selected-50-0"][-3] == "pending: healthy runs not measured"


def test_picks_and_models_are_summed_up() -> None:
    """Requirement: The table shows the best and random picks at the contest size, each model and every pair."""
    text = make_table().markdown(picks=20, seed=1)
    assert "## Picks of 2 old tests" in text
    assert "| 2 | mutants | 8 |" in text
    assert "| opus | 2 | 2 | 2 | 2 | 0 | 9, 9, 9 | 4, 4, 4 | 0, 0, 0 |" in text
    assert "* opus against neon: differ: opus above (spread mutants 0 against 0, answers 0 against 0)" in text
    assert text == make_table().markdown(picks=20, seed=1)


def test_edge_cases_still_print() -> None:
    """Requirement: Zero draws, no fault sets and a pick larger than the pool all print without a crash."""
    assert "| 2 | mutants | 8 |  |" in make_table().markdown(picks=0)
    empty = ArmTable("petstore", ReadingRule(SystemRules(LIMITS, 5), KillTables((), ())), [blind("opus", 1, 0, 0)])
    header = next(line for line in empty.markdown(picks=3).splitlines() if line.startswith("| Arm |"))
    assert header.count("|") == 12
    wide = ArmTable("petstore", ReadingRule(SystemRules(SizeLimits(9, 50), 5), tables()), [])
    assert "| 9 | mutants | 9 |" in wide.markdown(picks=3)


def test_names_must_be_unique() -> None:
    """Requirement: Two arms cannot share a row name."""
    with pytest.raises(ValueError, match="own name"):
        ArmTable("petstore", rule(), [blind("opus", 1, 9, 4), blind("opus", 1, 0, 0)])
