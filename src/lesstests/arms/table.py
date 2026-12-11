"""One Markdown table with the blind rewrite rows next to Reduce, the picks and the other controls."""

import statistics
from collections.abc import Sequence
from itertools import combinations

from lesstests.arms.reading import ReadingRule
from lesstests.arms.scoring import ArmKind, ArmScore


class ArmTable:
    """Writes the result tables of one system."""

    RULING = (
        "Ruling 1 of K27: a control is not in the contest, so it is valid when it passes all healthy runs and gives "
        "at most 2 false alarms. Its size is shown and is not part of its verdict. A blind run must stay inside the "
        "limits."
    )

    PAIRS = (
        "Two models differ when every run of one is above every run of the other on every fault set made here. "
        "The spread is highest minus lowest of each model per fault set made here."
    )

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
        limits, size = self._rule.rules.limits, self._rule.rules.limits.tests
        cases = f", {limits.cases} cases" if limits.cases is not None else ""
        head = ["Arm", "Kind", "Level", "Tests", "Cases", "Lines", "Healthy"]
        head += [f"{t.ref.name} of {len(t.old_caught)} ({t.ref.origin.value})" for t in tables]
        head += ["False alarms", "Valid", "Keeps", f"Beats the best pick of {size}"]
        intro = (
            f"Limits: {limits.tests} tests{cases}, {limits.lines} lines, no line over {limits.line_length} characters. "
            "Counts are faults the old suite also catches. Only fault sets made here decide a verdict. "
            "Pending means a fact the verdict needs was not measured."
        )
        rule = "|---|---|---|" + "---:|" * 3 + "---|" + "---:|" * (len(tables) + 1) + "---|---|---|"
        lines = [f"# Arms on {self._system}", "", intro, "", "| " + " | ".join(head) + " |", rule]
        for score in self._scores:
            reading = self._rule.read(score)
            healthy = "" if score.healthy_runs is None else f"{score.healthy_passed} of {score.healthy_runs}"
            counts = [self._cell(self._rule.count(score, table)) for table in tables]
            alarms = "" if score.harmless is None else f"{self._cell(score.false_alarms)} of {score.harmless}"
            level = score.level.value if score.level else ""
            sizes = [self._cell(value) for value in (score.size.tests, score.size.cases, score.size.lines)]
            verdicts = [verdict.word for verdict in (reading.valid, reading.keeps, reading.beats)]
            cells = [score.name, score.kind.value, level, *sizes, healthy, *counts, alarms, *verdicts]
            lines.append("| " + " | ".join(cells) + " |")
        lines += ["", self.RULING, "", *self._picks(picks, seed), "", *self._models(), ""]
        return "\n".join(lines)

    @staticmethod
    def _cell(value: object) -> str:
        return "" if value is None else str(value)

    def _picks(self, draws: int, seed: int) -> list[str]:
        """Show the best pick and the random picks at the size limit of the contest.

        Returns:
            The table lines.
        """
        size = self._rule.rules.limits.tests
        intro = f"The size limit of the contest. Random picks: {draws} seeded draws, lowest, quartiles and highest."
        head = "| Tests | Fault set | Best possible pick | Random picks |\n|---:|---|---:|---|"
        lines = [f"## Picks of {size} old tests", "", intro, "", head]
        best = self._rule.tables.best_picks(size)
        randoms = self._rule.tables.random_picks(size, draws, seed) if draws else {}
        for table in self._rule.tables.tables:
            counts = randoms.get(table.ref.name, [])
            middle = statistics.quantiles(counts, n=4) if len(counts) > 1 else counts * 3
            spread = ", ".join(f"{value:g}" for value in [min(counts), *middle, max(counts)]) if counts else ""
            lines.append(f"| {size} | {table.ref.name} | {best[table.ref.name]} | {spread} |")
        return lines

    def _models(self) -> list[str]:
        """Show each model and every pair of models.

        Returns:
            The table lines.
        """
        tables = self._rule.tables.tables
        head = "| Model | Runs | Valid | Keeps | Beats a pick | Pending | " + " | ".join(t.ref.name for t in tables)
        lines = ["## Per model", "", head + " |", "|---|---:|---:|---:|---:|---:|" + "---|" * len(tables)]
        summaries = self._rule.summarise(self.blind)
        for summary in summaries:
            found = [summary.spread.get(t.ref.name) for t in tables]
            spread = ["none" if s is None else f"{s[0]}, {s[1]:g}, {s[2]}" for s in found]
            counts = [summary.runs, summary.valid, summary.keeps, summary.beats, summary.pending]
            lines.append(f"| {summary.model} | " + " | ".join([*map(str, counts), *spread]) + " |")
        lines += ["", "## Model against model", "", self.PAIRS, ""]
        widths = {s.model: {n: hi - lo for n, (lo, _, hi) in s.spread.items()} for s in summaries}
        for left, right in combinations([s.model for s in summaries], 2):
            verdict = self._rule.compare(*([b for b in self.blind if b.model == m] for m in (left, right)))
            names = [t.ref.name for t in self._rule.deciding]
            spread = ", ".join(f"{n} {widths[left].get(n, '-')} against {widths[right].get(n, '-')}" for n in names)
            lines.append(f"* {left} against {right}: {verdict} (spread {spread})")
        return lines
