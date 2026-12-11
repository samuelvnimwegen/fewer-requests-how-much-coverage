import json
from pathlib import Path

import pytest
from fake_arms import ANSWERS, LIMITS, MUTANTS, POOL, blind, handin_folder, tables

from lesstests.arms.handin import BlindLevel, FaultSetRef, HandedInSuite, HandInError
from lesstests.arms.scoring import ArmKind, ArmScore, KillTable, RewriteScorer, UnsupportedSystemError


class FakeRunner:
    """Catches the faults it is told to and passes the healthy runs it is told to."""

    def __init__(self, catches: set[str], healthy: list[bool], harmless: tuple[str, ...] = ()) -> None:
        self.harmless = harmless
        self._catches = catches
        self._healthy = list(healthy)
        self.asked: list[str] = []

    def faults(self, ref: FaultSetRef) -> tuple[str, ...]:
        return {"answers": ("a0", "a1", "a2"), "benchmark": ("b0",)}[ref.name]

    def healthy(self) -> bool:
        return self._healthy.pop(0)

    def catches(self, fault_set: str, fault: str) -> bool:
        self.asked.append(fault)
        return fault in self._catches

    def alarms(self, change: str) -> bool:
        return change == "loud"


def test_picks_are_scored_from_the_kill_tables() -> None:
    """Requirement: A pick of old tests catches each fault with a killer in the pick."""
    score = tables().score("reduce-50-0", ArmKind.REDUCE, ["t1", "t3"])
    assert score.size.tests == 2
    assert score.caught["mutants"] == frozenset({"m0", "m1", "m2", "m3", "m4", "m8"})
    assert score.caught["answers"] == frozenset({"a0", "a1"})
    assert score.healthy_runs is None
    with pytest.raises(ValueError, match="outside the pool"):
        tables().score("x", ArmKind.RANDOM, ["t9"])


@pytest.mark.parametrize(("size", "mutants", "answers"), [(0, 0, 0), (1, 5, 2), (2, 8, 3), (3, 9, 4), (9, 9, 4)])
def test_best_pick_is_exact(size: int, mutants: int, answers: int) -> None:
    """Requirement: The best pick finds the highest count any pick of that size reaches."""
    assert tables().best_picks(size) == {"mutants": mutants, "answers": answers, "benchmark": min(size, 2)}


def test_random_picks_are_seeded() -> None:
    """Requirement: Random picks repeat under one seed and stay within the old suite."""
    first = tables().random_picks(2, 50, 7)
    assert first == tables().random_picks(2, 50, 7)
    assert len(first["mutants"]) == 50
    assert max(first["mutants"]) <= 8


def test_kill_tables_from_the_tool_and_the_kits(tmp_path: Path) -> None:
    """Requirement: kills.json of fault-run and the JSONL kill tables of the kits both load."""
    family = {"operation": "GET /pets", "command": None, "status": 200, "path": [0, "id"], "change": "drop"}
    kills = tmp_path / "kills.json"
    kills.write_text(json.dumps({"families": [{"family": family, "caught": ["t1"], "verdict": "client error"}]}))
    table = KillTable.from_kills(kills, ANSWERS)
    assert table.killers == {"GET /pets|-|200|0/id|drop": frozenset({"t1"})}
    rows = tmp_path / "mutants.jsonl"
    rows.write_text('{"id": "m1", "killed_by": ["t2"]}\n\n{"id": "m2", "killed_by": []}\n')
    table = KillTable.from_jsonl(rows, MUTANTS)
    assert table.old_caught == frozenset({"m1"})


def test_selection_versions_become_arms(tmp_path: Path) -> None:
    """Requirement: Selected becomes Reduce and every baseline draw a random pick, through the same scoring."""
    versions = [
        {"version": "selected", "budget": 0.5, "draw": 0, "tests": ["t1", "t2"]},
        {"version": "random", "budget": 0.5, "draw": 1, "tests": ["t3", "t4"]},
        {"version": "selected", "budget": "cover", "draw": 0, "tests": ["t1"]},
    ]
    path = tmp_path / "selection.json"
    path.write_text(json.dumps({"versions": versions}))
    scores = tables().score_selection(path)
    assert [(s.name, s.kind) for s in scores] == [
        ("selected-50-0", ArmKind.REDUCE),
        ("random-50-1", ArmKind.RANDOM),
        ("selected-cover-0", ArmKind.REDUCE),
    ]
    assert len(scores[0].caught["mutants"]) == 8


def test_rewrite_scorer_runs_every_allowed_set(tmp_path: Path) -> None:
    """Requirement: A handed in suite gets the same kind of score as a pick, with its healthy runs and level."""
    handin = HandedInSuite.load(handin_folder(tmp_path))
    runner = FakeRunner({"a0", "a2", "b0"}, [True, True, False])
    score = RewriteScorer(runner, healthy_runs=3).score(handin)
    assert score.kind is ArmKind.BLIND
    assert score.caught == {"answers": frozenset({"a0", "a2"}), "benchmark": frozenset({"b0"})}
    assert (score.healthy_passed, score.healthy_runs) == (2, 3)
    assert (score.false_alarms, score.harmless) == (None, None)
    assert (score.model, score.run, score.level, score.limits) == ("opus", 1, BlindLevel.COULD_NOT, LIMITS)


def test_rewrite_scorer_counts_alarms_and_only_named_sets(tmp_path: Path) -> None:
    """Requirement: Harmless changes count as false alarms and `only` limits the sets to allowed ones."""
    handin = HandedInSuite.load(handin_folder(tmp_path))
    runner = FakeRunner(set(), [True], ("loud", "quiet"))
    score = RewriteScorer(runner, healthy_runs=1).score(handin, ["answers"])
    assert set(score.caught) == {"answers"}
    assert (score.false_alarms, score.harmless) == (1, 2)
    with pytest.raises(HandInError, match="may not be scored on mutants"):
        RewriteScorer(runner, 1).score(handin, ["mutants"])


@pytest.mark.parametrize("system", ["fastapi", "booker", "google-drive"])
def test_other_systems_are_not_supported_yet(tmp_path: Path, system: str) -> None:
    """Requirement: A system without a runner fails before anything runs."""
    handin = HandedInSuite.load(handin_folder(tmp_path, system=system))
    runner = FakeRunner(set(), [])
    with pytest.raises(UnsupportedSystemError, match=f"{system}: not supported for this system yet"):
        RewriteScorer(runner).score(handin)


def test_score_round_trips_through_json() -> None:
    """Requirement: A saved score, also one an outside scorer wrote, reads back the same."""
    score = blind("sol", 2, 9, 4, false_alarms=1, harmless=10)
    assert ArmScore.from_dict(json.loads(json.dumps(score.to_dict()))) == score
    pick = tables().score("random-50-1", ArmKind.RANDOM, list(POOL[:2]))
    assert ArmScore.from_dict(json.loads(json.dumps(pick.to_dict()))) == pick
