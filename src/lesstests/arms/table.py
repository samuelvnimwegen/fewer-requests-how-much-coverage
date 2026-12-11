"""One Markdown table with the blind rewrite rows next to Reduce, the picks and the other controls."""

import statistics
from collections.abc import Sequence
from itertools import combinations

from lesstests.arms.reading import ModelSummary, ReadingRule
from lesstests.arms.scoring import ArmKind, ArmScore, AuditAnswer


class ArmTable:
    """Writes the result tables of one system."""

    RULING = (
        "Ruling 1 of K27: a control is not in the contest, so it is valid when it passes all healthy runs and gives "
        "at most 2 false alarms. Its size is shown and is not part of its verdict. A blind run must stay inside the "
        "limits. By Ruling 3 a run beats a pick when it catches more than the best pick of as many old tests as it "
        "has test functions. A tie is a no. The verdict is the one at the run's own size. The pick at the size limit "
        "is shown next to it. For a suite at or below the limit that bar is at least as hard. For a larger control "
        "it can be easier. By Ruling 4 the K24 guard list is not a fault set of K27, so on FastAPI only the 100 "
        "mutants and the 76 wrong answers decide. A study that marks any other set as made here is refused."
    )

    PAIRS = (
        "Two models differ when every run of one is above every run of the other on every fault set made here. "
        "The spread is highest minus lowest of each model per fault set made here."
    )

    AUDITS = (
        "Blind means that a run saw no faults, scores or earlier results (Ruling 2 of K27). Whether it stayed inside "
        "the kit is reported as found. A blind run whose session no audit has read yet says not audited."
    )

    def __init__(
        self, system: str, rule: ReadingRule, scores: Sequence[ArmScore], model_notes: dict[str, str] | None = None
    ) -> None:
        """Keep the reading rule, every arm and a sentence per model to print with each comparison of that model.

        Raises:
            ValueError: If two arms share a name, or a note names a model no blind run has.
        """
        names = [score.name for score in scores]
        if len(set(names)) != len(names):
            raise ValueError("Every arm needs its own name")
        self._system = system
        self._rule = rule
        self._scores = list(scores)
        self._notes = model_notes or {}
        if unknown := set(self._notes) - {score.model for score in self.blind}:
            raise ValueError(f"A model note names no model of a blind run: {', '.join(sorted(unknown))}")

    @property
    def blind(self) -> list[ArmScore]:
        """The blind rewrite runs."""
        return [score for score in self._scores if score.kind is ArmKind.BLIND]

    def markdown(self, picks: int = 1000, seed: int = 27) -> str:
        """Write every table.

        Returns:
            The tables as Markdown.

        Raises:
            ValueError: If `picks` is negative.
        """
        if picks < 0:
            raise ValueError("The number of random picks cannot be negative")
        tables = self._rule.tables.tables
        limits, size = self._rule.rules.limits, self._rule.rules.limits.tests
        cases = f", {limits.cases} cases" if limits.cases is not None else ""
        audited = any(score.saw or score.inside_kit for score in self._scores)
        audits = ["Saw faults, scores or earlier results", "Stayed inside the kit"] if audited else []
        head = ["Arm", "Kind", "Level", *audits, "Tests", "Cases", "Lines", "Healthy"]
        head += [f"{t.ref.name} of {len(t.old_caught)} ({t.ref.origin.value})" for t in tables]
        head += ["False alarms", "Valid", "Keeps", "Beats a pick of its size", f"Beats the pick of {size}"]
        intro = (
            f"Limits: {limits.tests} tests{cases}, {limits.lines} lines, no line over {limits.line_length} characters. "
            "Counts are faults the old suite also catches. Only fault sets made here decide a verdict. "
            "Pending means a fact the verdict needs was not measured."
        )
        rule = "|---|---|---|" + "---|" * len(audits) + "---:|" * 3 + "---|" + "---:|" * (len(tables) + 1) + "---|" * 4
        lines = [f"# Arms on {self._system}", "", intro, "", "| " + " | ".join(head) + " |", rule]
        for score in self._scores:
            reading = self._rule.read(score)
            healthy = "" if score.healthy_runs is None else f"{score.healthy_passed} of {score.healthy_runs}"
            counts = [self._cell(self._rule.count(score, table)) for table in tables]
            alarms = "" if score.harmless is None else f"{self._cell(score.false_alarms)} of {score.harmless}"
            level = ", ".join(part for part in (score.level.value if score.level else "", score.note) if part)
            sizes = [self._cell(value) for value in (score.size.tests, score.size.cases, score.size.lines)]
            verdicts = [verdict.word for verdict in (reading.valid, reading.keeps, reading.beats, reading.beats_limit)]
            answers = [self._answer(score, answer) for answer in (score.saw, score.inside_kit)] if audited else []
            cells = [self._safe(score.name), score.kind.value, self._safe(level), *answers, *sizes, healthy, *counts]
            lines.append("| " + " | ".join([*cells, alarms, *verdicts]) + " |")
        if marked := [f"{score.name} ({', '.join(score.marks)})" for score in self._scores if score.marks]:
            leave = "A reader may leave them out, so each model with a marked run is also shown without it."
            lines += ["", self._safe(f"Marked runs: {', '.join(marked)}. {leave}")]
        lines += ["", self.AUDITS] if audited else []
        lines += ["", self.RULING, "", *self._picks(picks, seed), "", *self._models(), ""]
        return "\n".join(lines)

    @staticmethod
    def _cell(value: object) -> str:
        return "" if value is None else str(value)

    @staticmethod
    def _safe(label: str) -> str:
        return " ".join(label.replace("|", "\\|").splitlines())

    @classmethod
    def _answer(cls, score: ArmScore, answer: AuditAnswer | None) -> str:
        """Show one audit answer of a run.

        Returns:
            The cell. A blind run without the answer reads not audited.
        """
        if answer is None:
            return "not audited" if score.kind is ArmKind.BLIND else ""
        return cls._safe(str(answer))

    def _picks(self, draws: int, seed: int) -> list[str]:
        """Show the best pick and the random picks at the size limit of the contest.

        Returns:
            The table lines.
        """
        size, pool = self._rule.rules.limits.tests, len(self._rule.tables.pool)
        intro = "The bar at the size limit, at least as hard for a suite at or below the limit."
        intro += f" Random picks: {draws} seeded draws, lowest, quartiles and highest."
        intro += f" The pool holds only {pool} old tests, so every pick takes all of them." if pool < size else ""
        intro += " A sampled kill table gives a lower bound, marked `at least`."
        head = "| Tests | Fault set | Best possible pick | Random picks |\n|---:|---|---:|---|"
        lines = [f"## Picks of {size} old tests", "", intro, "", head]
        best = self._rule.tables.best_picks(size)
        randoms = self._rule.tables.random_picks(size, draws, seed) if draws > 0 else {}
        for table in self._rule.tables.tables:
            counts = randoms.get(table.ref.name, [])
            middle = statistics.quantiles(counts, n=4, method="inclusive") if len(counts) > 1 else counts * 3
            bound = "" if table.complete else "at least "
            spread = bound + ", ".join(f"{value:g}" for value in [min(counts), *middle, max(counts)]) if counts else ""
            lines.append(f"| {size} | {self._safe(table.ref.name)} | {bound}{best[table.ref.name]} | {spread} |")
        return lines

    def _models(self) -> list[str]:
        """Show each model and every pair of models.

        Returns:
            The table lines.
        """
        tables = self._rule.tables.tables
        head = ["Model", "Runs", "Valid", "Keeps", "Beats a pick", "Pending", *(t.ref.name for t in tables)]
        rule = "|---|---:|---:|---:|---:|---:|" + "---|" * len(tables)
        lines = ["## Per model", "", "| " + " | ".join(head) + " |", rule]
        if not any(score.model for score in self.blind):
            lines.append("No blind run has a model. Give the study a registry to label them.")
        summaries = self._rule.summarise(self.blind)
        unmarked = {s.model: s for s in self._rule.summarise([score for score in self.blind if not score.marks])}
        marked = {score.model for score in self.blind if score.marks}
        for summary in summaries:
            lines.append(self._model_row(summary.model, summary))
            if summary.model in marked:
                lines.append(self._model_row(f"{summary.model} without marked runs", unmarked.get(summary.model)))
        notes = [f"* {model}: {note}" for model, note in self._notes.items()]
        leave = " The pairs use all runs, marked runs too. The rows without marked runs give the totals without them."
        pairs = self.PAIRS + (leave if marked else "")
        lines += ["", "## Model against model", "", pairs, "", *notes, *([""] if notes else [])]
        widths = {s.model: {n: hi - lo for n, (lo, _, hi) in s.spread.items()} for s in summaries}
        for left, right in combinations([s.model for s in summaries], 2):
            verdict = self._rule.compare(*([b for b in self.blind if b.model == m] for m in (left, right)))
            names = [t.ref.name for t in self._rule.deciding]
            spread = ", ".join(f"{n} {widths[left].get(n, '-')} against {widths[right].get(n, '-')}" for n in names)
            said = " ".join(self._notes.values())
            lines.append(f"* {left} against {right}: {verdict} (spread {spread})" + (f". {said}" if said else ""))
        return lines

    def _model_row(self, label: str, summary: ModelSummary | None) -> str:
        """Show the counts of one model, or of none of its runs when `summary` is None.

        Returns:
            The table line.
        """
        found = [summary.spread.get(t.ref.name) if summary else None for t in self._rule.tables.tables]
        spread = ["none" if s is None else f"{s[0]}, {s[1]:g}, {s[2]}" for s in found]
        counts = [summary.runs, summary.valid, summary.keeps, summary.beats, summary.pending] if summary else [0] * 5
        return f"| {label} | " + " | ".join([*map(str, counts), *spread]) + " |"
