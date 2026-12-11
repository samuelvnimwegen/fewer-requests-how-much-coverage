"""One score for every arm, whether it picks old tests or is a suite handed in from outside."""

import json
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, Self

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from lesstests.arms.handin import BlindLevel, FaultSetRef, HandedInSuite, HandInError, SizeLimits, SuiteSize


class ArmKind(StrEnum):
    """What an arm is. Every kind but the blind rewrite is a control."""

    BLIND = "blind rewrite"
    REDUCE = "reduce"
    RANDOM = "random pick"
    BEST_PICK = "best pick"
    OLD_SUITE = "old suite"
    PASTED = "pasted suite"
    HELPERS_ONLY = "helpers only"
    NOT_BLIND = "earlier rewrite, not blind"


class UnsupportedSystemError(ValueError):
    """The tool cannot run a handed in suite for this system yet."""


@dataclass(frozen=True, slots=True)
class ArmScore:
    """What one arm caught on each fault set, and the facts its validity rests on. Unknown facts are None.

    `harmless` counts the harmless changes the arm ran on and is None when the system has none.
    """

    name: str
    kind: ArmKind
    size: SuiteSize
    caught: dict[str, frozenset[str]]
    healthy_passed: int | None = None
    healthy_runs: int | None = None
    false_alarms: int | None = None
    harmless: int | None = None
    model: str | None = None
    run: int | None = None
    level: BlindLevel | None = None
    limits: SizeLimits | None = None

    def to_dict(self) -> dict[str, Any]:
        """Turn the score into JSON friendly data.

        Returns:
            The score as a dict.
        """
        size, limits = self.size, self.limits
        return {
            "name": self.name,
            "kind": self.kind.value,
            "size": {"tests": size.tests, "lines": size.lines, "longest_line": size.longest_line},
            "caught": {name: sorted(faults) for name, faults in self.caught.items()},
            "healthy_passed": self.healthy_passed,
            "healthy_runs": self.healthy_runs,
            "false_alarms": self.false_alarms,
            "harmless": self.harmless,
            "model": self.model,
            "run": self.run,
            "level": self.level and self.level.value,
            "limits": limits and {"tests": limits.tests, "lines": limits.lines, "line_length": limits.line_length},
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a score that this class or an outside scorer wrote.

        Returns:
            The score.
        """
        limits = raw.get("limits")
        return cls(
            raw["name"],
            ArmKind(raw["kind"]),
            SuiteSize(**raw["size"]),
            {name: frozenset(faults) for name, faults in raw["caught"].items()},
            raw.get("healthy_passed"),
            raw.get("healthy_runs"),
            raw.get("false_alarms"),
            raw.get("harmless"),
            raw.get("model"),
            raw.get("run"),
            BlindLevel(raw["level"]) if raw.get("level") else None,
            SizeLimits(**limits) if limits else None,
        )


@dataclass(frozen=True, slots=True)
class KillTable:
    """Which old tests catch each fault of one fault set. A fault no old test catches has an empty set."""

    ref: FaultSetRef
    killers: dict[str, frozenset[str]]

    @staticmethod
    def family_id(family: dict[str, Any]) -> str:
        """Name a response fault family, like `GET /pets|-|200|0/id|drop`.

        Returns:
            A stable id for one family.
        """
        path = "/".join(str(step) for step in family["path"])
        return f"{family['operation']}|{family['command'] or '-'}|{family['status']}|{path}|{family['change']}"

    @classmethod
    def from_kills(cls, path: Path, ref: FaultSetRef) -> Self:
        """Read `kills.json` of `fault-run`. It samples a few receivers per family, so a pick gets a lower bound.

        Returns:
            The kill table of the changed answers.
        """
        rows = json.loads(path.read_text(encoding="utf-8"))["families"]
        return cls(ref, {cls.family_id(row["family"]): frozenset(row["caught"]) for row in rows})

    @classmethod
    def from_jsonl(cls, path: Path, ref: FaultSetRef) -> Self:
        """Read a kill table with one `{"id": ..., "killed_by": [...]}` row per line, as the run K kits write.

        Returns:
            The kill table.
        """
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return cls(ref, {row["id"]: frozenset(row["killed_by"]) for row in rows})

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
        if size == 0:
            return 0

        # Variables are one per test, then one per fault. A fault counts only when a picked test kills it.
        rows = np.zeros((len(faults), len(tests) + len(faults)))
        index = {test: column for column, test in enumerate(tests)}
        for row, fault in enumerate(faults):
            rows[row, len(tests) + row] = 1
            for test in self.killers[fault]:
                rows[row, index[test]] = -1
        picked = np.concatenate([np.ones(len(tests)), np.zeros(len(faults))])
        cost = np.concatenate([np.zeros(len(tests)), -np.ones(len(faults))])
        result = milp(
            cost,
            constraints=[LinearConstraint(rows, -np.inf, 0), LinearConstraint(picked, 0, size)],
            integrality=np.ones(len(cost)),
            bounds=Bounds(0, 1),
        )
        if not result.success:
            raise RuntimeError(f"The best pick of {size} tests on {self.ref.name} has no solution: {result.message}")
        return round(-result.fun)


@dataclass(frozen=True, slots=True)
class KillTables:
    """The kill tables of one system and the old tests any pick draws from."""

    tables: tuple[KillTable, ...]
    pool: tuple[str, ...]
    _best: dict[int, dict[str, int]] = field(default_factory=dict, compare=False)

    def score(self, name: str, kind: ArmKind, tests: Sequence[str]) -> ArmScore:
        """Score a pick of old tests. Old tests passed when recorded, so their healthy runs stay unknown.

        Returns:
            The score of the pick.

        Raises:
            ValueError: If the pick holds a test outside the pool.
        """
        if unknown := set(tests) - set(self.pool):
            raise ValueError(f"{name} picks tests outside the pool: {', '.join(sorted(unknown))}")
        return ArmScore(name, kind, SuiteSize(len(tests)), {t.ref.name: t.caught(tests) for t in self.tables})

    def score_selection(self, path: Path) -> list[ArmScore]:
        """Score every version of a `selection.json`: Selected is Reduce and every baseline draw is a random pick.

        Returns:
            One score per version.
        """
        versions = json.loads(path.read_text(encoding="utf-8"))["versions"]
        scores = []
        for version in versions:
            kind = ArmKind.REDUCE if version["version"] == "selected" else ArmKind.RANDOM
            label = "cover" if version["budget"] == "cover" else f"{round(100 * version['budget'])}"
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
        """Draw seeded random picks of `size` old tests and count what each catches against the old suite.

        Returns:
            The counts of all draws per fault set.
        """
        rng = random.Random(seed)
        picks = [rng.sample(self.pool, size) for _ in range(draws)]
        return {t.ref.name: [len(t.caught(pick)) for pick in picks] for t in self.tables}


class SuiteRunner(Protocol):
    """Runs one handed in suite on one system. One class per system implements it."""

    harmless: tuple[str, ...]

    def faults(self, ref: FaultSetRef) -> tuple[str, ...]:
        """List the faults of a set this runner can put in.

        Returns:
            The fault ids, named as in the kill table of the set.
        """
        ...

    def healthy(self) -> bool:
        """Run the suite once on the healthy system.

        Returns:
            Whether every test passed.
        """
        ...

    def catches(self, fault_set: str, fault: str) -> bool:
        """Run the suite with one fault in.

        Returns:
            Whether at least one test failed or errored.
        """
        ...

    def alarms(self, change: str) -> bool:
        """Run the suite with one harmless change in.

        Returns:
            Whether at least one test failed or errored.
        """
        ...


class RewriteScorer:
    """Scores a handed in suite on a runner and returns the same score a pick of old tests gets."""

    SUPPORTED = frozenset({"petstore", "fineract"})

    def __init__(self, runner: SuiteRunner, healthy_runs: int = 5) -> None:
        """Keep the runner. K27 runs Fineract healthy three times and the others five times."""
        self._runner = runner
        self._healthy_runs = healthy_runs

    @classmethod
    def check(cls, system: str) -> None:
        """Stop early for a system without a runner.

        Raises:
            UnsupportedSystemError: If the tool has no runner for the system.
        """
        if system not in cls.SUPPORTED:
            known = ", ".join(sorted(cls.SUPPORTED))
            raise UnsupportedSystemError(f"{system}: not supported for this system yet. Runners exist for {known}.")

    def score(self, handin: HandedInSuite, only: Sequence[str] = ()) -> ArmScore:
        """Run the healthy checks, the allowed fault sets, or `only` the named ones, and every harmless change.

        Returns:
            The score of the handed in suite.

        Raises:
            HandInError: If a named fault set is not one the manifest allows.
        """
        manifest = handin.manifest
        self.check(manifest.system)
        refs = [ref for ref in manifest.fault_sets if not only or ref.name in only]
        if missing := set(only) - {ref.name for ref in refs}:
            raise HandInError(f"{handin.name} may not be scored on {', '.join(sorted(missing))}")
        passed = sum(self._runner.healthy() for _ in range(self._healthy_runs))
        caught = {}
        for ref in refs:
            caught[ref.name] = frozenset(f for f in self._runner.faults(ref) if self._runner.catches(ref.name, f))
        harmless = self._runner.harmless
        return ArmScore(
            handin.name,
            ArmKind.BLIND,
            manifest.size,
            caught,
            passed,
            self._healthy_runs,
            sum(self._runner.alarms(change) for change in harmless) if harmless else None,
            len(harmless) or None,
            manifest.model,
            manifest.run,
            manifest.level,
            manifest.limits,
        )
