import pytest
from fake_arms import LIMITS, blind, tables

from lesstests.arms.handin import BlindLevel
from lesstests.arms.reading import ReadingRule
from lesstests.arms.scoring import ArmKind
from lesstests.arms.table import ArmTable


def make_table() -> ArmTable:
    kills = tables()
    controls = [
        kills.score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"]),
        kills.score("selected-50-0", ArmKind.REDUCE, ["t1", "t2"]),
    ]
    runs = [
        blind("opus", 1, 9, 4),
        blind("opus", 2, 9, 4),
        blind("neon", 1, 6, 2, level=BlindLevel.DID_NOT, false_alarms=1, harmless=10),
    ]
    return ArmTable("petstore", ReadingRule(LIMITS, kills), [*controls, *runs])


def test_blind_rows_sit_next_to_the_controls() -> None:
    """Requirement: One table holds controls and blind runs, with the level and the origin of each fault set."""
    text = make_table().markdown(picks=20, seed=1)
    header = next(line for line in text.splitlines() if line.startswith("| Arm |"))
    assert "mutants of 9 (made here)" in header
    assert "answers of 4 (made here)" in header
    assert "benchmark of 2 (public)" in header
    rows = {line.split(" | ")[0][2:]: line.split(" | ") for line in text.splitlines() if line.startswith("| ")}
    assert rows["old suite"][1:3] == ["old suite", ""]
    assert rows["old suite"][-4:] == ["no", "no", "no", "unknown |"]
    assert rows["selected-50-0"][1] == "reduce"
    assert rows["petstore-opus-1"][1:7] == ["blind rewrite", "could not", "2", "40", "5 of 5", "9"]
    assert rows["petstore-opus-1"][-4:] == ["yes", "yes", "yes", " |"]
    assert rows["petstore-neon-1"][2] == "did not"
    assert "1 of 10" in rows["petstore-neon-1"]


def test_picks_and_models_are_summed_up() -> None:
    """Requirement: The table shows the best and random picks, each model and every pair of models."""
    text = make_table().markdown(picks=20, seed=1)
    assert "| 2 | mutants | 8 |" in text
    assert "| opus | 2 | 2 | 2 | 2 | 9, 9, 9 | 4, 4, 4 | 0, 0, 0 |" in text
    assert "* opus against neon: differ: opus above (spread mutants 0 against 0, answers 0 against 0)" in text
    assert text == make_table().markdown(picks=20, seed=1)


def test_names_must_be_unique() -> None:
    """Requirement: Two arms cannot share a row name."""
    with pytest.raises(ValueError, match="own name"):
        ArmTable("petstore", ReadingRule(LIMITS, tables()), [blind("opus", 1, 9, 4), blind("opus", 1, 0, 0)])
