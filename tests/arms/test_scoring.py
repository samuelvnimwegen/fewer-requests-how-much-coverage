import json
from pathlib import Path

import pytest
from fake_arms import ANSWERS, DATA, MUTANTS, POOL, tables

from lesstests.arms.scoring import ArmKind, KillTable, KillTables, SuiteRunners, UnsupportedSystemError


def test_picks_are_scored_from_the_kill_tables() -> None:
    """Requirement: A pick of old tests catches each fault with a killer in the pick and misses every other."""
    score = tables().score("reduce-50-0", ArmKind.REDUCE, ["t1", "t3"])
    assert score.size.tests == 2
    assert score.caught["mutants"] == frozenset({"m0", "m1", "m2", "m3", "m4", "m8"})
    assert score.missed["mutants"] == frozenset({"m5", "m6", "m7", "m9"})
    assert score.caught["answers"] == frozenset({"a0", "a1"})
    assert score.healthy_runs is None
    with pytest.raises(ValueError, match="outside the pool"):
        tables().score("x", ArmKind.RANDOM, ["t9"])


@pytest.mark.parametrize(("size", "mutants", "answers"), [(0, 0, 0), (1, 5, 2), (2, 8, 3), (3, 9, 4), (9, 9, 4)])
def test_best_pick_is_exact(size: int, mutants: int, answers: int) -> None:
    """Requirement: The best pick finds the highest count any pick of that size reaches."""
    assert tables().best_picks(size) == {"mutants": mutants, "answers": answers, "benchmark": min(size, 2)}


def test_random_picks_are_seeded_and_fit_a_small_pool() -> None:
    """Requirement: Random picks repeat under one seed, and a size above the pool takes the whole pool."""
    first = tables().random_picks(2, 50, 7)
    assert first == tables().random_picks(2, 50, 7)
    assert len(first["mutants"]) == 50
    assert max(first["mutants"]) <= 8
    assert tables().random_picks(9, 2, 7)["mutants"] == [9, 9]


def test_best_and_random_picks_share_one_pool() -> None:
    """Requirement: A killer outside the pool is refused, and the default pool is every killer."""
    table = KillTable(MUTANTS, {"m0": frozenset({"c"})})
    with pytest.raises(ValueError, match="outside the pool: c"):
        KillTables((table,), ("a",))
    assert KillTables.of([table]).pool == ("c",)
    assert KillTables.of([table], ["a", "c"]).pool == ("a", "c")


def test_kill_table_rows_take_every_kit_form(tmp_path: Path) -> None:
    """Requirement: JSON lines and JSON lists load, with `killed_by` or `killers`, as lists or Python list text."""
    rows = tmp_path / "mutants.jsonl"
    rows.write_text('{"id": "m1", "killed_by": "[\'t2\']"}\n\n{"id": "m2", "killers": []}\n')
    table = KillTable.from_rows(rows, MUTANTS)
    assert table.killers == {"m1": frozenset({"t2"}), "m2": frozenset()}
    assert table.old_caught == frozenset({"m1"})
    listed = tmp_path / "table.json"
    listed.write_text(json.dumps([{"id": "m1", "killed_by": ["t1"]}]))
    assert KillTable.from_rows(listed, MUTANTS, complete=False) == KillTable(MUTANTS, {"m1": frozenset({"t1"})}, False)


def test_real_kill_tables_load() -> None:
    """Requirement: The Booker table, the FastAPI mutant rows and the FastAPI wrong answer CSV of K27 load."""
    booker = KillTable.from_rows(DATA / "booker-table.json", MUTANTS)
    assert len(booker.killers) == 4
    assert len(booker.old_caught) == 3
    fastapi = KillTable.from_rows(DATA / "fastapi-mutants.jsonl", MUTANTS)
    assert fastapi.old_caught == frozenset({"M0004", "M0005"})
    answers = KillTable.from_csv(DATA / "fastapi-wrong-answers.csv", ANSWERS)
    assert answers.killers == {"K19_0006": frozenset({"tests/api/routes/test_items.py::test_delete_item"})}


def test_only_cuts_a_table_to_a_sample() -> None:
    """Requirement: A table cut to a sample keeps those faults and refuses an id it does not know."""
    table = tables().tables[0]
    assert set(table.only(["m0", "m9"]).killers) == {"m0", "m9"}
    with pytest.raises(ValueError, match="has no fault x"):
        table.only(["x"])


def test_selection_versions_become_arms(tmp_path: Path) -> None:
    """Requirement: Selected becomes Reduce, a baseline draw a random pick, and close budgets keep their own names."""
    versions = [
        {"version": "selected", "budget": 0.121, "draw": 0, "tests": ["t1", "t2"]},
        {"version": "selected", "budget": 0.122, "draw": 0, "tests": ["t1", "t2"]},
        {"version": "random", "budget": 0.5, "draw": 1, "tests": ["t3", "t4"]},
        {"version": "selected", "budget": "cover", "draw": 0, "tests": ["t1"]},
    ]
    path = tmp_path / "selection.json"
    path.write_text(json.dumps({"versions": versions}))
    scores = tables().score_selection(path)
    assert [(s.name, s.kind) for s in scores] == [
        ("selected-12.1-0", ArmKind.REDUCE),
        ("selected-12.2-0", ArmKind.REDUCE),
        ("random-50-1", ArmKind.RANDOM),
        ("selected-cover-0", ArmKind.REDUCE),
    ]
    assert len(scores[0].caught["mutants"]) == 8


def test_cover_groups_become_arms(tmp_path: Path) -> None:
    """Requirement: The `groups` of `select --objective tests` read as the old suite and Reduce."""
    groups = {"Original": {"name": "Original", "tests": list(POOL)}, "Select": {"name": "Select", "tests": ["t1"]}}
    path = tmp_path / "selection.json"
    path.write_text(json.dumps({"groups": groups}))
    scores = tables().score_selection(path)
    assert [(s.name, s.kind, s.size.tests) for s in scores] == [
        ("Original", ArmKind.OLD_SUITE, 4),
        ("Select", ArmKind.REDUCE, 1),
    ]


@pytest.mark.parametrize("system", ["fastapi", "booker", "fineract", "petstore"])
def test_no_system_has_a_live_runner_yet(system: str) -> None:
    """Requirement: Every system answers that live scoring is not supported yet."""
    with pytest.raises(UnsupportedSystemError, match=f"{system}: live scoring of a handed in suite is not supported"):
        SuiteRunners.of(system)


def test_repeated_ids_and_names_are_refused(tmp_path: Path) -> None:
    """Requirement: A repeated fault id, pool test or set name fails instead of silently replacing a row."""
    rows = tmp_path / "rows.jsonl"
    rows.write_text('{"id": "m1", "killed_by": []}\n{"id": "m1", "killed_by": ["t1"]}\n')
    with pytest.raises(ValueError, match="repeats a fault id"):
        KillTable.from_rows(rows, MUTANTS)
    table = KillTable(MUTANTS, {"m0": frozenset({"a"})})
    with pytest.raises(ValueError, match="repeats a test or two fault sets share a name"):
        KillTables((table,), ("a", "a"))
    with pytest.raises(ValueError, match="repeats a test or two fault sets share a name"):
        KillTables((table, table), ("a",))
    with pytest.raises(ValueError, match="Give the full pool of old tests"):
        KillTables((table,), ("b",))


def test_a_pick_on_a_sampled_table_misses_nothing_for_sure() -> None:
    """Requirement: An untried test C on a sampled table leaves x and y unknown, not missed."""
    table = KillTable(MUTANTS, {"x": frozenset({"A"}), "y": frozenset({"B"})}, complete=False)
    score = KillTables((table,), ("A", "B", "C")).score("pick-c", ArmKind.RANDOM, ["C"])
    assert score.caught == {"mutants": frozenset()}
    assert score.missed == {}
