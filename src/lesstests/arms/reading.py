"""The reading rule of the K27 design: valid, keeps, beats a pick, per model and between models.

Every verdict is True, False or None, and None means a fact it rests on is unknown.
"""

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from lesstests.arms.handin import SizeLimits
from lesstests.arms.scoring import ArmScore, KillTable, KillTables


class Tri:
    """Joins verdicts that may be unknown."""

    @staticmethod
    def all(values: Iterable[bool | None]) -> bool | None:
        """Join like `and`, but with unknown in the middle.

        Returns:
            False if any is False, else None if any is None, else True.
        """
        found = list(values)
        if False in found:
            return False
        return None if None in found else True

    @staticmethod
    def word(value: bool | None) -> str:
        """Show a verdict in a table.

        Returns:
            `yes`, `no` or `unknown`.
        """
        return {True: "yes", False: "no", None: "unknown"}[value]


@dataclass(frozen=True, slots=True)
class RunReading:
    """The three verdicts of one run."""

    valid: bool | None
    keeps: bool | None
    beats: bool | None


@dataclass(frozen=True, slots=True)
class ModelSummary:
    """What the runs of one model did on one system. `spread` holds the lowest, middle and highest count per set."""

    model: str
    runs: int
    valid: int
    keeps: int
    beats: int
    spread: dict[str, tuple[int, float, int]]


class ReadingRule:
    """Reads arm scores against the old suite and the best pick. Only fault sets made here decide a verdict.

    Counts are made on the faults the old suite catches, since every fault set of the design is cut to those.
    """

    def __init__(self, limits: SizeLimits, tables: KillTables, max_false_alarms: int = 2, share: float = 0.95) -> None:
        """Keep the limits of the system and the kill tables of its fault sets."""
        self.limits = limits
        self.tables = tables
        self._max_false_alarms = max_false_alarms
        self._share = share

    @property
    def deciding(self) -> tuple[KillTable, ...]:
        """The kill tables of the fault sets made here."""
        return tuple(table for table in self.tables.tables if table.ref.decides)

    def count(self, score: ArmScore, table: KillTable) -> int | None:
        """Count the faults of a set the arm caught that the old suite also catches.

        Returns:
            The count, or None when the arm was not scored on the set.
        """
        caught = score.caught.get(table.ref.name)
        return None if caught is None else len(caught & table.old_caught)

    def valid(self, score: ArmScore, waive_limits: bool = False) -> bool | None:
        """Check the limits, the healthy runs and the false alarms.

        Returns:
            The verdict.

        Raises:
            ValueError: If the arm was made under other limits than the system's.
        """
        if score.limits is not None and score.limits != self.limits:
            raise ValueError(f"{score.name} was made under {score.limits}, the system uses {self.limits}")
        within = True if waive_limits else self.limits.allows(score.size)
        healthy = None
        if score.healthy_runs is not None and score.healthy_passed is not None:
            healthy = score.healthy_runs > 0 and score.healthy_passed == score.healthy_runs
        alarms = None if score.harmless is not None and score.false_alarms is None else True
        if score.false_alarms is not None:
            alarms = score.false_alarms <= self._max_false_alarms
        return Tri.all([within, healthy, alarms])

    def read(self, score: ArmScore, waive_limits: bool = False) -> RunReading:
        """Read one run. With no fault set made here, keeps and beats stay unknown.

        Returns:
            The three verdicts.
        """
        valid = self.valid(score, waive_limits)
        best = self.tables.best_picks(score.size.tests)
        keeps: list[bool | None] = [valid] if self.deciding else [valid, None]
        beats = list(keeps)
        for table in self.deciding:
            count = self.count(score, table)
            keeps.append(None if count is None else count >= self._share * len(table.old_caught))
            beats.append(None if count is None else count > best[table.ref.name])
        return RunReading(valid, Tri.all(keeps), Tri.all(beats))

    def summarise(self, scores: Sequence[ArmScore]) -> list[ModelSummary]:
        """Sum up the runs of each model in the order the models first appear.

        Returns:
            One summary per model.
        """
        summaries = []
        for model in dict.fromkeys(score.model for score in scores if score.model):
            runs = [score for score in scores if score.model == model]
            readings = [self.read(run) for run in runs]
            spread = {}
            for table in self.tables.tables:
                counts = [count for run in runs if (count := self.count(run, table)) is not None]
                if counts:
                    spread[table.ref.name] = (min(counts), statistics.median(counts), max(counts))
            summaries.append(
                ModelSummary(
                    model,
                    len(runs),
                    sum(r.valid is True for r in readings),
                    sum(r.keeps is True for r in readings),
                    sum(r.beats is True for r in readings),
                    spread,
                )
            )
        return summaries

    def compare(self, left: Sequence[ArmScore], right: Sequence[ArmScore]) -> str:
        """Two models differ when all runs of one are above all runs of the other on every set made here.

        Returns:
            Which model is above, `no clear difference`, or why the rule cannot be read.
        """
        if not left or not right:
            return "not enough scored runs"
        if not self.deciding:
            return "no fault set made here"
        above = {True: True, False: True}
        for table in self.deciding:
            counts = [[self.count(run, table) for run in runs] for runs in (left, right)]
            if None in counts[0] or None in counts[1]:
                return "not every run was scored on " + table.ref.name
            a, b = ([c for c in side if c is not None] for side in counts)
            above[True] &= min(a) > max(b)
            above[False] &= min(b) > max(a)
        if above[True]:
            return f"differ: {left[0].model} above"
        return f"differ: {right[0].model} above" if above[False] else "no clear difference"
