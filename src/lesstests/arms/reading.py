"""The reading rule of the K27 design: valid, keeps, beats a pick, per model and between models."""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar, Self

from lesstests.arms.handin import Origin, SizeLimits
from lesstests.arms.scoring import ArmKind, ArmScore, KillTable, KillTables
from lesstests.arms.verdict import Verdict


@dataclass(frozen=True, slots=True)
class SystemRules:
    """What the design asks of every suite on one system: the limits, the healthy runs and the harmless changes."""

    limits: SizeLimits
    healthy_runs: int
    harmless: int = 0
    max_false_alarms: int = 2
    share_percent: int = 95

    # The healthy runs and harmless changes the frozen K27 design gives per system.
    DESIGN: ClassVar[dict[str, tuple[int, int]]] = {"fastapi": (5, 10), "booker": (5, 0), "fineract": (3, 0)}

    @classmethod
    def of(cls, system: str, limits: SizeLimits) -> Self:
        """Take the healthy runs and harmless changes of a system from the design.

        Returns:
            The rules.

        Raises:
            ValueError: If the design names no such system.
        """
        if system not in cls.DESIGN:
            raise ValueError(f"The design gives no healthy runs for {system}. Known: {', '.join(cls.DESIGN)}")
        return cls(limits, *cls.DESIGN[system])


@dataclass(frozen=True, slots=True)
class Count:
    """How many faults the old suite catches that an arm caught, and how many of them were not measured."""

    caught: int
    unmeasured: int

    def __str__(self) -> str:
        """Show the count as a table cell.

        Returns:
            The count, with the faults not measured in brackets when there are any.
        """
        return f"{self.caught} ({self.unmeasured} not measured)" if self.unmeasured else str(self.caught)


@dataclass(frozen=True, slots=True)
class RunReading:
    """The three verdicts of one run."""

    valid: Verdict
    keeps: Verdict
    beats: Verdict


@dataclass(frozen=True, slots=True)
class ModelSummary:
    """What the runs of one model did on one system. `spread` holds the lowest, middle and highest count per set."""

    model: str
    runs: int
    valid: int
    keeps: int
    beats: int
    pending: int
    spread: dict[str, tuple[int, float, int]]


class ReadingRule:
    """Reads arm scores against the old suite and the best pick. Only fault sets made here decide a verdict.

    Counts are made on the faults the old suite catches, since every fault set of the design is cut to those. The best
    pick has the size limit of the contest, as the controls of the design and the FastAPI table use.
    """

    def __init__(self, rules: SystemRules, tables: KillTables) -> None:
        """Keep the rules of the system and the kill tables of its fault sets."""
        self.rules = rules
        self.tables = tables

    @property
    def deciding(self) -> tuple[KillTable, ...]:
        """The kill tables of the fault sets made here."""
        return tuple(table for table in self.tables.tables if table.ref.origin is Origin.MADE_HERE)

    def count(self, score: ArmScore, table: KillTable) -> Count | None:
        """Count the faults of a set the arm caught that the old suite also catches.

        Returns:
            The count, or None when the arm was not scored on the set at all.
        """
        caught = score.caught.get(table.ref.name)
        if caught is None:
            return None
        missed = score.missed.get(table.ref.name, frozenset())
        return Count(len(caught & table.old_caught), len(table.old_caught - caught - missed))

    def healthy(self, score: ArmScore) -> Verdict:
        """Check that every healthy run the design asks for was measured and passed.

        Returns:
            The verdict.
        """
        need, runs, passed = self.rules.healthy_runs, score.healthy_runs, score.healthy_passed
        if runs is None or passed is None:
            return Verdict.pending("healthy runs not measured")
        if passed < runs:
            return Verdict(False, f"{runs - passed} healthy runs failed")
        return Verdict(True) if runs >= need else Verdict.pending(f"only {runs} of {need} healthy runs measured")

    def quiet(self, score: ArmScore) -> Verdict:
        """Check the false alarms on every harmless change the design asks for.

        Returns:
            The verdict.
        """
        need = self.rules.harmless
        if need == 0:
            return Verdict(True)
        if score.harmless is None or score.false_alarms is None:
            return Verdict.pending("harmless changes not measured")
        quiet = score.harmless - score.false_alarms
        reason = f"only {score.harmless} of {need} harmless changes measured"
        return Verdict.bound(quiet, quiet + max(0, need - score.harmless), need - self.rules.max_false_alarms, reason)

    def valid(self, score: ArmScore) -> Verdict:
        """Check the limits, the healthy runs and the false alarms. By Ruling 1 a control skips the limits.

        Returns:
            The verdict.
        """
        found = [self.healthy(score), self.quiet(score)]
        if score.kind is not ArmKind.BLIND:
            return Verdict.all(found)
        if score.limits is not None and score.limits != self.rules.limits:
            return Verdict(False, f"made under {score.limits}")
        return Verdict.all([self.rules.limits.allows(score.size), *found])

    def read(self, score: ArmScore) -> RunReading:
        """Read one run. Keeps and beats are pending without a complete kill table of a set made here.

        Returns:
            The three verdicts.
        """
        valid = self.valid(score)
        none = [(Verdict.pending("no fault set made here"),) * 2]
        pairs = [self.decide(score, table) for table in self.deciding] or none
        keeps, beats = zip(*pairs, strict=True)
        return RunReading(valid, Verdict.all([valid, *keeps]), Verdict.all([valid, *beats]))

    def decide(self, score: ArmScore, table: KillTable) -> tuple[Verdict, ...]:
        """Decide keeps and beats on one fault set made here.

        Returns:
            Whether the run keeps 95 of every 100 old catches, and whether it beats the best pick of the size limit.
        """
        name, count = table.ref.name, self.count(score, table)
        if not table.complete or count is None:
            why = f"kill table of {name} is sampled" if not table.complete else f"not scored on {name}"
            return Verdict.pending(why), Verdict.pending(why)
        high, reason = count.caught + count.unmeasured, f"{count.unmeasured} faults of {name} not measured"
        share = -(-self.rules.share_percent * len(table.old_caught) // 100)
        best = self.tables.best_picks(self.rules.limits.tests)[name]
        return Verdict.bound(count.caught, high, share, reason), Verdict.bound(count.caught, high, best + 1, reason)

    def summarise(self, scores: Sequence[ArmScore]) -> list[ModelSummary]:
        """Sum up the runs of each model in the order the models first appear.

        Returns:
            One summary per model.
        """
        summaries = []
        for model in dict.fromkeys(score.model for score in scores if score.model):
            runs = [score for score in scores if score.model == model]
            seen = [self.read(run) for run in runs]
            spread = {}
            for table in self.tables.tables:
                counts = [count.caught for run in runs if (count := self.count(run, table)) is not None]
                if counts:
                    spread[table.ref.name] = (min(counts), statistics.median(counts), max(counts))
            valid, keeps, beats = ([getattr(r, n).value for r in seen].count(True) for n in ("valid", "keeps", "beats"))
            pending = sum(None in (r.valid.value, r.keeps.value, r.beats.value) for r in seen)
            summaries.append(ModelSummary(model, len(runs), valid, keeps, beats, pending, spread))
        return summaries

    def compare(self, left: Sequence[ArmScore], right: Sequence[ArmScore]) -> str:
        """Two models differ when all runs of one are above all runs of the other on every set made here.

        Returns:
            Which model is above, `no clear difference`, or why the rule cannot be read yet.
        """
        if not left or not right:
            return "not enough scored runs"
        if not self.deciding:
            return "no fault set made here"
        above = {True: True, False: True}
        for table in self.deciding:
            counts = [[self.count(run, table) for run in runs] for runs in (left, right)]
            if any(count is None or count.unmeasured for side in counts for count in side):
                return f"pending: not every run was fully measured on {table.ref.name}"
            a, b = ([count.caught for count in side if count is not None] for side in counts)
            above[True] &= min(a) > max(b)
            above[False] &= min(b) > max(a)
        if above[True]:
            return f"differ: {left[0].model} above"
        return f"differ: {right[0].model} above" if above[False] else "no clear difference"
