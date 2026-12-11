"""The reading rule of the K27 design: valid, keeps, beats a pick, per model and between models."""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import ClassVar, Self

from lesstests.arms.handin import Origin, SizeLimits
from lesstests.arms.scoring import ArmKind, ArmScore, KillTable, KillTables
from lesstests.arms.verdict import Verdict


@dataclass(frozen=True, slots=True)
class SystemRules:
    """What the design asks of every suite on one system.

    `required` maps each fault set made here that the design names to the number of old catches it holds.
    """

    limits: SizeLimits
    healthy_runs: int
    harmless: int = 0
    required: dict[str, int] = field(default_factory=dict)
    max_false_alarms: int = 2
    share_percent: int = 95

    # Kit limits, healthy runs, harmless changes and required fault sets per system, from the frozen K27 design.
    # By Ruling 4 the K24 guard list is not a fault set, so FastAPI has exactly two. Booker counts the tests that
    # run against its test limit, so its case limit equals its test limit.
    DESIGN: ClassVar[dict[str, tuple[SizeLimits, int, int, dict[str, int]]]] = {
        "fastapi": (SizeLimits(13, 222, 13), 5, 10, {"mutants": 100, "wrong_answers": 76}),
        "booker": (SizeLimits(9, 125, 9), 5, 0, {"mutants": 100}),
        "fineract": (SizeLimits(8, 242, 8), 3, 0, {"mutants": 30}),
    }

    @classmethod
    def of(cls, system: str, limits: SizeLimits | None = None) -> Self:
        """Take the kit limits, healthy runs, harmless changes and required fault sets of a system from the design.

        Returns:
            The rules.

        Raises:
            ValueError: If the design names no such system, or `limits` differ from the kit limits of the system.
        """
        if system not in cls.DESIGN:
            known = ", ".join(cls.DESIGN)
            raise ValueError(f"The K27 design names no system {system}. The reading rule knows {known}.")
        kit = cls.DESIGN[system][0]
        if limits is not None and limits != kit:
            raise ValueError(f"The study limits {limits} differ from the kit limits {kit} of {system}")
        return cls(*cls.DESIGN[system])


@dataclass(frozen=True, slots=True)
class Count:
    """How many faults the old suite catches that an arm caught, and how many of them were not measured.

    `strict` is a stricter count shown beside it, or None where the scorer gives none. `strict_unmeasured` counts the
    faults whose strict result is not known.
    """

    caught: int
    unmeasured: int
    strict: int | None = None
    strict_unmeasured: int = 0

    def __str__(self) -> str:
        """Show the count as a table cell.

        Returns:
            The count, with the faults not measured and the strict count in brackets when there are any.
        """
        parts = [f"{self.unmeasured} not measured"] if self.unmeasured else []
        if self.strict is not None:
            vague = f" with {self.strict_unmeasured} not measured" if self.strict_unmeasured else ""
            parts.append(f"strict {self.strict}{vague}" + ("" if self.strict == self.caught else ", the counts differ"))
        return f"{self.caught} ({', '.join(parts)})" if parts else str(self.caught)


@dataclass(frozen=True, slots=True)
class RunReading:
    """The verdicts of one run. `beats` is against a pick of the run's own size, `beats_limit` the pick at the limit."""

    valid: Verdict
    keeps: Verdict
    beats: Verdict
    beats_limit: Verdict


@dataclass(frozen=True, slots=True)
class Spread:
    """The lowest, middle and highest count of some runs on one fault set, and how many runs gave a count.

    `partial` runs have faults not measured, so their counts are only the catches seen.
    """

    low: int
    middle: float
    high: int
    runs: int
    partial: int = 0

    @classmethod
    def of(cls, counts: Sequence[int], partial: int = 0) -> Self | None:
        """Take the range of some counts, `partial` of them from runs with faults not measured.

        Returns:
            The range, or None without counts.
        """
        return cls(min(counts), statistics.median(counts), max(counts), len(counts), partial) if counts else None

    def covering(self, runs: int, fewer_than: int) -> str:
        """Show the range with the runs it covers when they are fewer than `fewer_than`, out of `runs`.

        Returns:
            The range and what it covers. A range with a run not fully measured is a lower bound, marked `at least`.
        """
        over = f" over {self.runs} of {runs} runs" if self.runs < fewer_than else ""
        partial = f", {self.partial} of these {self.runs} runs not fully measured" if self.partial else ""
        return ("at least " if self.partial else "") + f"{self}{over}{partial}"

    @property
    def width(self) -> int:
        """Highest minus lowest.

        Returns:
            The width.
        """
        return self.high - self.low

    def __str__(self) -> str:
        """Show the three counts.

        Returns:
            Lowest, middle and highest.
        """
        return f"{self.low}, {self.middle:g}, {self.high}"


@dataclass(frozen=True, slots=True)
class ModelSummary:
    """What the runs of one model did on one system. `spread` holds the range of the runs with a count per set.

    `strict` holds the same for the runs with a strict count.
    """

    model: str
    runs: int
    valid: int
    keeps: int
    beats: int
    pending: int
    spread: dict[str, Spread]
    strict: dict[str, Spread] = field(default_factory=dict)


class ReadingRule:
    """Reads arm scores against the old suite and the best pick. Only fault sets made here decide a verdict.

    Counts are made on the faults the old suite catches, since every fault set of the design is cut to those.
    """

    def __init__(self, rules: SystemRules, tables: KillTables) -> None:
        """Keep the rules of the system and the kill tables of its fault sets."""
        self.rules = rules
        self.tables = tables

    @property
    def deciding(self) -> tuple[KillTable, ...]:
        """The kill tables of the fault sets made here."""
        return tuple(table for table in self.tables.tables if table.ref.origin is Origin.MADE_HERE)

    @property
    def gaps(self) -> list[str]:
        """Why the study cannot decide keeps or beats: a missing or short required set, or a sampled kill table."""
        found = {table.ref.name: table for table in self.deciding}
        gaps = [f"kill table of {name} is sampled" for name, table in found.items() if not table.complete]
        for name, size in self.rules.required.items():
            if name not in found:
                gaps.append(f"required fault set {name} is missing")
            elif (held := len(found[name].old_caught)) != size:
                gaps.append(f"{name} holds {held} old catches, the design asks {size}")
        return gaps or ([] if self.deciding else ["no fault set made here"])

    def count(self, score: ArmScore, table: KillTable) -> Count | None:
        """Count the faults of a set the arm caught that the old suite also catches.

        Returns:
            The count, or None when the arm was not scored on the set at all.
        """
        caught = score.caught.get(table.ref.name)
        if caught is None:
            return None
        unknown = table.old_caught - caught - score.missed.get(table.ref.name, frozenset())
        if (strict := score.strict.get(table.ref.name)) is None:
            return Count(len(caught & table.old_caught), len(unknown))

        # A fault the loose count could not measure has no strict result either.
        vague = (unknown | score.strict_unknown.get(table.ref.name, frozenset())) & table.old_caught - strict
        return Count(len(caught & table.old_caught), len(unknown), len(strict & table.old_caught), len(vague))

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
        """Check the false alarms. As the FastAPI scorer does, every harmless change must be measured.

        Returns:
            No when more than the allowed alarms are known, pending while a change is unmeasured, else yes.
        """
        need, measured, alarms = self.rules.harmless, score.harmless, score.false_alarms
        if need == 0:
            return Verdict(True)
        if measured is None or alarms is None:
            return Verdict.pending("harmless changes not measured")
        if alarms > self.rules.max_false_alarms:
            return Verdict(False, f"{alarms} false alarms")
        if measured != need:
            return Verdict.pending(f"{measured} harmless changes measured, the design has {need}")
        return Verdict(True)

    def valid(self, score: ArmScore) -> Verdict:
        """Check the limits, the healthy runs and the false alarms. By Ruling 1 a control skips the limits.

        Returns:
            The verdict, pending with the reason when the scorer has no result yet.
        """
        if score.waiting:
            return Verdict.pending(score.waiting)
        found = [self.healthy(score), self.quiet(score)]
        if score.kind is not ArmKind.BLIND:
            return Verdict.all(found)
        if score.limits is not None and score.limits != self.rules.limits:
            return Verdict(False, f"made under {score.limits}")
        return Verdict.all([self.rules.limits.allows(score.size), *found])

    def read(self, score: ArmScore) -> RunReading:
        """Read one run. By Ruling 3 the verdict is the one against the best pick of the run's own size.

        Returns:
            The verdicts.
        """
        valid, size, limit = self.valid(score), score.size.tests, self.rules.limits.tests
        if gaps := self.gaps:
            wait = Verdict.all([valid, Verdict.pending(", ".join(gaps))])
            return RunReading(valid, wait, wait, wait)
        keeps = Verdict.all([valid, *(self.keeps(score, table) for table in self.deciding)])
        own = Verdict.pending("size not counted") if size is None else Verdict.all(self.beats(score, size))
        return RunReading(valid, keeps, Verdict.all([valid, own]), Verdict.all([valid, *self.beats(score, limit)]))

    def keeps(self, score: ArmScore, table: KillTable) -> Verdict:
        """Check that the run catches 95 of every 100 old catches of one set.

        Returns:
            The verdict.
        """
        count = self.count(score, table)
        if count is None:
            return Verdict.pending(f"not scored on {table.ref.name}")
        share = -(-self.rules.share_percent * len(table.old_caught) // 100)
        reason = f"{count.unmeasured} faults of {table.ref.name} not measured"
        return Verdict.bound(count.caught, count.caught + count.unmeasured, share, reason)

    def beats(self, score: ArmScore, size: int) -> list[Verdict]:
        """Check that the run catches more than the best pick of `size` old tests on every set. A tie is a no.

        Returns:
            One verdict per fault set made here.
        """
        best, found = self.tables.best_picks(size), []
        for table in self.deciding:
            if (count := self.count(score, table)) is None:
                found.append(Verdict.pending(f"not scored on {table.ref.name}"))
                continue
            reason = f"{count.unmeasured} faults of {table.ref.name} not measured"
            found.append(Verdict.bound(count.caught, count.caught + count.unmeasured, best[table.ref.name] + 1, reason))
        return found

    def summarise(self, scores: Sequence[ArmScore]) -> list[ModelSummary]:
        """Sum up the runs of each model in the order the models first appear.

        Returns:
            One summary per model.
        """
        summaries = []
        for model in dict.fromkeys(score.model for score in scores if score.model):
            runs = [score for score in scores if score.model == model]
            seen = [self.read(run) for run in runs]
            spread, strict = {}, {}
            for table in self.tables.tables:
                counts = [count for run in runs if (count := self.count(run, table)) is not None]
                partial = [count for count in counts if count.unmeasured]
                if found := Spread.of([count.caught for count in counts], len(partial)):
                    spread[table.ref.name] = found
                stricter = sum(count.strict_unmeasured > 0 for count in counts)
                if found := Spread.of([count.strict for count in counts if count.strict is not None], stricter):
                    strict[table.ref.name] = found
            valid, keeps, beats = ([getattr(r, n).value for r in seen].count(True) for n in ("valid", "keeps", "beats"))
            pending = sum(None in (r.valid.value, r.keeps.value, r.beats.value) for r in seen)
            summaries.append(ModelSummary(model, len(runs), valid, keeps, beats, pending, spread, strict))
        return summaries

    def compare(self, left: Sequence[ArmScore], right: Sequence[ArmScore]) -> str:
        """Two models differ when all runs of one are above all runs of the other on every set made here.

        Returns:
            Which model is above, or `no clear difference` with the missing evidence named.
        """
        if not left or not right:
            return "no clear difference (pending: not enough scored runs)"
        if gaps := self.gaps:
            return f"no clear difference (pending: {', '.join(gaps)})"
        above = {True: True, False: True}
        for table in self.deciding:
            counts = [[self.count(run, table) for run in runs] for runs in (left, right)]
            if any(count is None or count.unmeasured for side in counts for count in side):
                return f"no clear difference (pending: not every run was fully measured on {table.ref.name})"
            a, b = ([count.caught for count in side if count is not None] for side in counts)
            above[True] &= min(a) > max(b)
            above[False] &= min(b) > max(a)
        if above[True]:
            return f"differ: {left[0].model} above"
        return f"differ: {right[0].model} above" if above[False] else "no clear difference"

    @staticmethod
    def pending_reason(verdict: str) -> str | None:
        """Take the reason out of a comparison that waits for evidence.

        Returns:
            The reason, or None when the comparison decided.
        """
        head = "no clear difference (pending: "
        return verdict.removeprefix(head).removesuffix(")") if verdict.startswith(head) else None
