"""One score for every arm, whether it picks old tests or is a suite scored outside the tool."""

import ast
import csv
import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol, Self

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from lesstests.arms.handin import BlindLevel, FaultSetRef, HandedInSuite, SizeLimits, SuiteSize


class ArmKind(StrEnum):
    """What an arm is. Every kind but the blind rewrite is a control."""

    BLIND = "blind rewrite"
    REDUCE = "reduce"
    RANDOM = "random pick"
    OLD_SUITE = "old suite"
    PASTED = "pasted suite"
    HELPERS_ONLY = "helpers only"
    NOT_BLIND = "earlier rewrite, not blind"


class UnsupportedSystemError(ValueError):
    """The tool cannot run a handed in suite for this system yet."""


@dataclass(frozen=True, slots=True)
class AuditAnswer:
    """The yes or no of a session audit on one run, with its note."""

    yes: bool
    note: str | None = None

    @classmethod
    def parse(cls, value: object, note: object = None) -> Self:
        """Read the answer a study file gives.

        Returns:
            The answer.

        Raises:
            ValueError: If the value is not `yes` or `no`.
        """
        if value not in ("yes", "no"):
            raise ValueError(f"An audit answer is yes or no, not {value!r}")
        return cls(value == "yes", None if note is None else str(note))


@dataclass(frozen=True, slots=True)
class ArmScore:
    """What one arm caught and missed on each fault set, and the facts its validity rests on.

    A fault in neither `caught` nor `missed` was not measured. Unknown facts are None. `healthy_runs` and `harmless`
    count what was measured. `note` and a `saw` of yes mark a run, `strict` never decides, `void` never counts.
    """

    name: str
    kind: ArmKind
    size: SuiteSize
    caught: dict[str, frozenset[str]]
    missed: dict[str, frozenset[str]] = field(default_factory=dict)
    healthy_passed: int | None = None
    healthy_runs: int | None = None
    false_alarms: int | None = None
    harmless: int | None = None
    model: str | None = None
    run: int | None = None
    level: BlindLevel | None = None
    limits: SizeLimits | None = None
    note: str | None = None
    strict: dict[str, frozenset[str]] = field(default_factory=dict)
    waiting: str | None = None
    saw: AuditAnswer | None = None
    inside_kit: AuditAnswer | None = None
    strict_unknown: dict[str, frozenset[str]] = field(default_factory=dict)
    void: str | None = None

    def __post_init__(self) -> None:
        """Keep one spelling per model, so `Sol` and `sol` are one model."""
        # The class is frozen, so the lower case spelling has to go in past its own setter.
        if self.model is not None:
            object.__setattr__(self, "model", self.model.lower())

    @property
    def marks(self) -> list[str]:
        """Why a reader may leave the run out.

        Returns:
            The marks. An empty list means the run is not marked, as for every void attempt.
        """
        seen = "saw faults, scores or earlier results" if self.saw and self.saw.yes else None
        return [] if self.void else [mark for mark in (self.note, seen) if mark]


@dataclass(frozen=True, slots=True)
class KillTable:
    """Which old tests catch each fault of one fault set. A fault no old test catches has an empty set.

    `complete` is False when the table tried only some old tests per fault. Such a table cannot decide keeps or beats.
    """

    ref: FaultSetRef
    killers: dict[str, frozenset[str]]
    complete: bool = True

    @classmethod
    def from_rows(cls, path: Path, ref: FaultSetRef, complete: bool = True) -> Self:
        """Read a JSON list or JSON lines of `{"id": ..., "killed_by": [...]}`. `killers` may stand for `killed_by`.

        Returns:
            The kill table.

        Raises:
            ValueError: If a fault id repeats.
        """
        text = path.read_text(encoding="utf-8")
        rows = json.loads(text) if text.lstrip().startswith("[") else [json.loads(x) for x in text.splitlines() if x]
        killers = {row["id"]: row["killed_by"] if "killed_by" in row else row["killers"] for row in rows}
        if len(killers) != len(rows):
            raise ValueError(f"{path} repeats a fault id")

        # The FastAPI kit wrote some lists as Python text, like "['tests/a.py::test_b']".
        found = {fault: frozenset(ast.literal_eval(k) if isinstance(k, str) else k) for fault, k in killers.items()}
        return cls(ref, found, complete)

    @classmethod
    def from_csv(cls, path: Path, ref: FaultSetRef, complete: bool = True) -> Self:
        """Read one row per fault and old test, with the columns `fault`, `test` and `killed` (`True` or `False`).

        Returns:
            The kill table.
        """
        table: dict[str, set[str]] = {}
        with path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                table.setdefault(row["fault"], set()).update([row["test"]] if row["killed"] == "True" else [])
        return cls(ref, {fault: frozenset(tests) for fault, tests in table.items()}, complete)

    def only(self, ids: Sequence[str]) -> "KillTable":
        """Cut the table to the faults a design samples.

        Returns:
            The smaller table.

        Raises:
            ValueError: If an id is not in the table.
        """
        if unknown := set(ids) - set(self.killers):
            raise ValueError(f"{self.ref.name} has no fault {', '.join(sorted(unknown)[:3])}")
        return KillTable(self.ref, {fault: self.killers[fault] for fault in ids}, self.complete)

    @property
    def old_caught(self) -> frozenset[str]:
        """The faults the old suite catches. Every count of an arm is made against this set."""
        return frozenset(fault for fault, tests in self.killers.items() if tests)

    def caught(self, tests: Sequence[str]) -> frozenset[str]:
        """Find the faults a pick of old tests catches.

        Returns:
            The faults with at least one killer in the pick.
        """
        kept = set(tests)
        return frozenset(fault for fault, killers in self.killers.items() if not killers.isdisjoint(kept))

    def best_pick(self, size: int) -> int:
        """Solve for the most faults any pick of `size` old tests catches.

        Returns:
            The highest count.

        Raises:
            RuntimeError: If the solver finds no answer.
        """
        faults = sorted(self.old_caught)
        tests = sorted({test for fault in faults for test in self.killers[fault]})
        if size >= len(tests):
            return len(faults)

        # Variables are one per test, then one per fault. A fault counts only when a picked test kills it.
        rows = np.zeros((len(faults), len(tests) + len(faults)))
        index = {test: column for column, test in enumerate(tests)}
        for row, fault in enumerate(faults):
            rows[row, len(tests) + row] = 1
            for test in self.killers[fault]:
                rows[row, index[test]] = -1
        picked = np.concatenate([np.ones(len(tests)), np.zeros(len(faults))])
        cost = np.concatenate([np.zeros(len(tests)), -np.ones(len(faults))])
        limits = [LinearConstraint(rows, -np.inf, 0), LinearConstraint(picked, 0, size)]
        result = milp(cost, constraints=limits, integrality=np.ones(len(cost)), bounds=Bounds(0, 1))
        if not result.success:
            raise RuntimeError(f"The best pick of {size} tests on {self.ref.name} has no solution: {result.message}")
        return round(-result.fun)


@dataclass(frozen=True, slots=True)
class KillTables:
    """The kill tables of one system and the pool of old tests that the best and the random picks both draw from."""

    tables: tuple[KillTable, ...]
    pool: tuple[str, ...]
    _best: dict[int, dict[str, int]] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        """Refuse a killer outside the pool, so the best pick can never use a test a random pick cannot draw.

        Raises:
            ValueError: If a kill table names a test outside the pool, a test repeats, or two sets share a name.
        """
        killers = {test for table in self.tables for tests in table.killers.values() for test in tests}
        if outside := killers - set(self.pool):
            shown = ", ".join(sorted(outside)[:3])
            raise ValueError(f"Kill tables name tests outside the pool: {shown}. Give the full pool of old tests.")
        if len(set(self.pool)) != len(self.pool) or len({t.ref.name for t in self.tables}) != len(self.tables):
            raise ValueError("The pool repeats a test or two fault sets share a name")

    @classmethod
    def of(cls, tables: Sequence[KillTable], pool: Sequence[str] = ()) -> Self:
        """Join the tables, with every killer as the pool unless a pool is given.

        Returns:
            The kill tables.
        """
        killers = {test for table in tables for tests in table.killers.values() for test in tests}
        return cls(tuple(tables), tuple(pool or sorted(killers)))

    def score(self, name: str, kind: ArmKind, tests: Sequence[str]) -> ArmScore:
        """Score a pick of old tests. Old tests passed when recorded, so their healthy runs stay unknown.

        On a sampled kill table only the catches are known, so the pick misses nothing for sure.

        Returns:
            The score of the pick.

        Raises:
            ValueError: If the pick holds a test outside the pool.
        """
        if unknown := set(tests) - set(self.pool):
            shown = ", ".join(sorted(unknown)[:3])
            raise ValueError(f"{name} picks tests outside the pool: {shown}. Give the full pool of old tests.")
        caught = {t.ref.name: t.caught(tests) for t in self.tables}
        missed = {t.ref.name: frozenset(t.killers) - caught[t.ref.name] for t in self.tables if t.complete}
        return ArmScore(name, kind, SuiteSize(len(tests)), caught, missed)

    def score_selection(self, path: Path) -> list[ArmScore]:
        """Score a `selection.json` of `select`, or the `groups` that `select --objective tests` writes.

        Returns:
            One score per version: Selected and Select are Reduce, a baseline draw is a random pick.
        """
        raw = json.loads(path.read_text(encoding="utf-8"))
        if "groups" in raw:
            kinds = {"Original": ArmKind.OLD_SUITE}
            groups = raw["groups"].values()
            return [self.score(g["name"], kinds.get(g["name"], ArmKind.REDUCE), g["tests"]) for g in groups]
        scores = []
        for version in raw["versions"]:
            kind = ArmKind.REDUCE if version["version"] == "selected" else ArmKind.RANDOM
            label = "cover" if version["budget"] == "cover" else f"{100 * version['budget']:g}"
            scores.append(self.score(f"{version['version']}-{label}-{version['draw']}", kind, version["tests"]))
        return scores

    def best_picks(self, size: int) -> dict[str, int]:
        """Find the best pick of `size` old tests on every fault set.

        Returns:
            The highest count per fault set.
        """
        if size not in self._best:
            self._best[size] = {table.ref.name: table.best_pick(size) for table in self.tables}
        return self._best[size]

    def random_picks(self, size: int, draws: int, seed: int) -> dict[str, list[int]]:
        """Draw seeded random picks of `size` old tests, or of the whole pool when it is smaller.

        Returns:
            The counts of all draws per fault set.
        """
        rng = random.Random(seed)
        picks = [rng.sample(self.pool, min(size, len(self.pool))) for _ in range(draws)]
        return {t.ref.name: [len(t.caught(pick)) for pick in picks] for t in self.tables}


class SuiteRunner(Protocol):
    """Scores one handed in suite live on one system. One class per system will implement it.

    It must leave a fault it cannot decide out of both `caught` and `missed`, so missing evidence is never a miss.
    """

    def score(self, handin: HandedInSuite) -> ArmScore:
        """Run the healthy checks, the fault sets the manifest allows and the harmless changes.

        Returns:
            The score of the handed in suite.
        """
        ...


class SuiteRunners:
    """Finds the live runner of a system. No system has one yet, so scores come from outside scorers."""

    RUNNERS: dict[str, SuiteRunner] = {}

    @classmethod
    def of(cls, system: str) -> SuiteRunner:
        """Find the runner of a system.

        Returns:
            The runner.

        Raises:
            UnsupportedSystemError: If the system has no runner.
        """
        if system not in cls.RUNNERS:
            raise UnsupportedSystemError(f"{system}: live scoring of a handed in suite is not supported yet")
        return cls.RUNNERS[system]
