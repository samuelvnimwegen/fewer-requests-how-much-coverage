"""One Markdown table with the blind rewrite rows next to Reduce, the picks and the other controls."""

import statistics
from collections.abc import Sequence
from itertools import combinations

from lesstests.arms.reading import ReadingRule, Tri
from lesstests.arms.scoring import ArmKind, ArmScore


class ArmTable:
    """Writes the result tables of one system. Controls are read twice: as written and with the limits waived."""

    def __init__(self, system: str, rule: ReadingRule, scores: Sequence[ArmScore]) -> None:
        """Keep the reading rule and every arm, controls and blind runs together.

        Raises:
            ValueError: If two arms share a name.
        """
        names = [score.name for score in scores]
        if len(set(names)) != len(names):
            raise ValueError("Every arm needs its own name")
        self._system = system
        self._rule = rule
        self._scores = list(scores)

    @property
    def blind(self) -> list[ArmScore]:
        """The blind rewrite runs."""
        return [score for score in self._scores if score.kind is ArmKind.BLIND]

    def markdown(self, picks: int = 1000, seed: int = 27) -> str:
        """Write every table.

        Returns:
            The tables as Markdown.
        """
        tables = self._rule.tables.tables
        sets = [f"{t.ref.name} of {len(t.old_caught)} ({t.ref.origin.value})" for t in tables]
        limits = self._rule.limits
        lines = [
            f"# Arms on {self._system}",
            "",
            f"Limits: {limits.tests} tests, {limits.lines} lines, no line over {limits.line_length} characters. "
            "Counts are faults the old suite also catches. Only fault sets made here decide a verdict. "
            "Unknown means a fact the verdict needs was not measured.",
            "",
            "| Arm | Kind | Level | Tests | Lines | Healthy | " + " | ".join(sets) + " | False alarms | Valid | Keeps "
            "| Beats a pick | Keeps, limits waived |",
            "|---|---|---|---:|---:|---|" + "---:|" * len(sets) + "---:|---|---|---|---|",
        ]
        for score in self._scores:
            reading = self._rule.read(score)
            waived = "" if score.kind is ArmKind.BLIND else Tri.word(self._rule.read(score, waive_limits=True).keeps)
            healthy = "" if score.healthy_runs is None else f"{score.healthy_passed} of {score.healthy_runs}"
            counts = [self._cell(self._rule.count(score, table)) for table in tables]
            alarms = "" if score.harmless is None else f"{self._cell(score.false_alarms)} of {score.harmless}"
            verdicts = [Tri.word(reading.valid), Tri.word(reading.keeps), Tri.word(reading.beats), waived]
            level = score.level.value if score.level else ""
            row = [score.name, score.kind.value, level, str(score.size.tests), self._cell(score.size.lines), healthy]
            lines.append("| " + " | ".join([*row, *counts, alarms, *verdicts]) + " |")
        lines += ["", *self._picks(picks, seed), "", *self._models(), ""]
        return "\n".join(lines)

    @staticmethod
    def _cell(value: int | None) -> str:
        return "" if value is None else str(value)

    def _picks(self, draws: int, seed: int) -> list[str]:
        """Show the best pick and the random picks at each size a blind run has.

        Returns:
            The table lines.
        """
        lines = [
            "## Picks of old tests",
            "",
            f"Random picks: {draws} seeded draws, lowest, quartiles and highest.",
            "",
            "| Tests | Fault set | Best possible pick | Random picks |",
            "|---:|---|---:|---|",
        ]
        for size in sorted({score.size.tests for score in self.blind}):
            best = self._rule.tables.best_picks(size)
            randoms = self._rule.tables.random_picks(size, draws, seed)
            for table in self._rule.tables.tables:
                counts = randoms[table.ref.name]
                middle = statistics.quantiles(counts, n=4) if len(counts) > 1 else counts * 3
                spread = ", ".join(f"{value:g}" for value in [min(counts), *middle, max(counts)])
                lines.append(f"| {size} | {table.ref.name} | {best[table.ref.name]} | {spread} |")
        return lines

    def _models(self) -> list[str]:
        """Show each model and every pair of models.

        Returns:
            The table lines.
        """
        tables = self._rule.tables.tables
        lines = [
            "## Per model",
            "",
            "| Model | Runs | Valid | Keeps | Beats a pick | " + " | ".join(t.ref.name for t in tables) + " |",
            "|---|---:|---:|---:|---:|" + "---|" * len(tables),
        ]
        summaries = self._rule.summarise(self.blind)
        for summary in summaries:
            spread = [
                "none" if (s := summary.spread.get(t.ref.name)) is None else f"{s[0]}, {s[1]:g}, {s[2]}" for t in tables
            ]
            counts = [summary.runs, summary.valid, summary.keeps, summary.beats]
            lines.append(f"| {summary.model} | " + " | ".join([*map(str, counts), *spread]) + " |")
        lines += [
            "",
            "## Model against model",
            "",
            "Two models differ when every run of one is above every run of the other on every fault set made here. "
            "The spread is highest minus lowest of each model per fault set made here.",
            "",
        ]
        widths = {s.model: {n: hi - lo for n, (lo, _, hi) in s.spread.items()} for s in summaries}
        for left, right in combinations([s.model for s in summaries], 2):
            verdict = self._rule.compare(*([b for b in self.blind if b.model == m] for m in (left, right)))
            spread = ", ".join(
                f"{t.ref.name} {widths[left].get(t.ref.name, '-')} against {widths[right].get(t.ref.name, '-')}"
                for t in self._rule.deciding
            )
            lines.append(f"* {left} against {right}: {verdict} (spread {spread})")
        return lines
