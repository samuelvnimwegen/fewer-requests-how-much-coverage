"""One Markdown table with the blind rewrite rows next to Reduce, the picks and the other controls."""

import statistics
from collections.abc import Sequence
from itertools import combinations

from lesstests.arms.reading import ModelSummary, ReadingRule, RunReading
from lesstests.arms.scoring import ArmKind, ArmScore, AuditAnswer, KillTable


class ArmTable:
    """Writes the result tables of one system."""

    RULING = (
        "Ruling 1 of K27: a control is not in the contest, so it is valid when it passes all healthy runs and gives "
        "at most 2 false alarms. Its size is shown and is not part of its verdict. A blind run must stay inside the "
        "limits. By Ruling 3 a run beats a pick when it catches more than the best pick of as many old tests as it "
        "has test functions. A tie is a no. The verdict is the one at the run's own size. The pick at the size limit "
        "is shown next to it. For a suite at or below the limit that bar is at least as hard. For a larger control "
        "it can be easier."
    )

    FASTAPI = (
        "By Ruling 4 the K24 guard list is not a fault set of K27, so on FastAPI only the 100 mutants and the 76 wrong "
        "answers decide. A study that marks any other set as made here is refused."
    )

    MODELS = (
        "A range gives the lowest, middle and highest count of the runs with a count on that fault set, and says how "
        "many runs that is when it is fewer."
    )

    MODELS_STRICT = (
        "The strict range covers the same runs as the range beside it, unless it states its own runs because fewer "
        "runs have a strict count."
    )

    MODELS_PARTIAL = (
        "A range with a run that was not fully measured gives only the catches seen, so it reads at least and says how "
        "many such runs it holds."
    )

    PAIRS = (
        "Two models differ when every run of one is above every run of the other on every fault set made here. "
        "The spread is highest minus lowest of each model per fault set made here."
    )

    PAIRS_KNOWN = (
        "It is known only when every run of the model was fully measured on that set and its kill table is not sampled."
    )

    LEVEL = (
        "Kind names the arm a run was set up as. Level says how it was set up. Could not means the maker ran as its "
        "own Unix user, set up to keep it away from the files of the study."
    )

    HELD = "How well that held for a run is in the audit columns and their notes."

    DID_NOT = "Did not means it ran as the main user, so only its session record shows what it read."

    AUDITS = (
        "The two audit columns give what an auditor of another model read in the session record of the run (Ruling 2 "
        "of K27). So they say what the record shows, not what happened outside it. Saw faults, scores or earlier "
        "results is yes when the record shows that a fault list, a score or a result of another run reached the maker "
        "while it could still change its suite. Where the record cannot tell, that column gives yes. Stayed inside "
        "the kit is no when the record shows that the maker got something back from outside its kit and its own "
        "home: a reply about a file or folder of the experiment or of another user, also a listing or the details of "
        "a file such as its mode, owner, size or date without its text, another user's process information, or an "
        "answer from the network (Ruling 10). An attempt that was refused, ordinary tool output that gives no such "
        "information, the maker's own scratch files and what the harness itself puts in front of a maker do not make "
        "a no. Where the record cannot tell whether "
        "something came back, the column gives no. Not reported means the study file gives no answer for that column."
    )

    VOID = "A void run has no score and is left out of the model rows, the Runs count and every pair."

    UNLISTED = "A blank level means the study gives no registry level for that blind run."

    STRICT = (
        "A loose count takes a fault when a test failed or errored while it was on. The strict count also asks that "
        "a failed or errored test reached the changed place (Ruling 9 of K27). Only the loose count of a scored suite "
        "decides a verdict. The best pick of old tests still comes from the strict catches of the old tests."
    )

    LEAVE = "A reader may leave a marked blind run out, so each model with one is also shown without it."

    def __init__(
        self, system: str, rule: ReadingRule, scores: Sequence[ArmScore], model_notes: dict[str, str] | None = None
    ) -> None:
        """Keep the reading rule, every arm and a sentence per model to print after every comparison of two models.

        Raises:
            ValueError: If two arms share a name, or a note names a model no blind run has or one another note names.
        """
        names = [score.name for score in scores]
        if len(set(names)) != len(names):
            raise ValueError("Every arm needs its own name")
        self._system = system
        self._rule = rule
        self._scores = list(scores)
        self._notes = {model.lower(): note for model, note in (model_notes or {}).items()}
        if len(self._notes) != len(model_notes or {}):
            raise ValueError("Two model notes name one model in another case")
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

        # A sampled kill table may miss old catches, so its set and every count on it are lower bounds.
        head += [f"{t.ref.name} of {self._bound(t)}{len(t.old_caught)} ({t.ref.origin.value})" for t in tables]
        head += ["False alarms", "Valid", "Keeps", "Beats a pick of its size", f"Beats the pick of {size}"]
        intro = (
            f"Limits: {limits.tests} tests{cases}, {limits.lines} lines, no line over {limits.line_length} characters. "
            "Counts are faults the old suite also catches. Only fault sets made here decide a verdict. "
            "Pending means a fact the verdict needs was not measured."
        )
        rule = "|---|---|---|" + "---|" * len(audits) + "---:|" * 3 + "---|" + "---:|" * (len(tables) + 1) + "---|" * 4
        lines = [f"# Arms on {self._system}", "", intro, "", "| " + " | ".join(head) + " |", rule]
        notes: list[str] = []
        for score in self._scores:
            reading = self._rule.read(score)
            healthy = "" if score.healthy_runs is None else f"{score.healthy_passed} of {score.healthy_runs}"
            counts = [self._cell(self._rule.count(score, table)) for table in tables]
            alarms = "" if score.harmless is None else f"{self._cell(score.false_alarms)} of {score.harmless}"
            void = f"void, {score.void}" if score.void else ""
            level = ", ".join(part for part in (score.level.value if score.level else "", score.note, void) if part)
            sizes = [self._cell(value) for value in (score.size.tests, score.size.cases, score.size.lines)]
            verdicts = ["void"] * 4 if score.void else self._verdicts(reading)

            found = zip(audits, (score.saw, score.inside_kit), strict=False)
            answers = [self._answer(score, column, answer, notes) for column, answer in found]
            cells = [self._safe(score.name), score.kind.value, self._safe(level), *answers, *sizes, healthy, *counts]
            lines.append("| " + " | ".join([*cells, alarms, *verdicts]) + " |")
        unlisted = [self.UNLISTED] if any(score.level is None for score in self.blind) else []
        held, audit = ([self.HELD], [self.AUDITS]) if audited else ([], [])
        legend = [self.LEVEL, *held, self.DID_NOT, *unlisted, *audit]
        lines += ["", " ".join(legend)] if audited or unlisted or any(score.level for score in self._scores) else []
        lines += ["", self.STRICT] if any(score.strict for score in self._scores) else []
        if void := [f"{score.name} ({score.void})" for score in self._scores if score.void]:
            lines += ["", self._safe(f"Void runs: {', '.join(void)}.") + f" {self.VOID}"]
        if marked := [score for score in self._scores if score.marks]:
            named = ", ".join(f"{score.name} ({', '.join(score.marks)})" for score in marked)
            filtered = any(score.kind is ArmKind.BLIND and score.model for score in marked)
            lines += ["", self._safe(f"Marked runs: {named}.") + (f" {self.LEAVE}" if filtered else "")]
        lines += ["", "Audit notes:", "", *notes] if notes else []
        ruling = self.RULING + (f" {self.FASTAPI}" if self._system == "fastapi" else "")
        lines += ["", ruling, "", *self._picks(picks, seed), "", *self._models(), ""]
        return "\n".join(lines)

    @staticmethod
    def _cell(value: object) -> str:
        return "" if value is None else str(value)

    @staticmethod
    def _bound(table: KillTable) -> str:
        """Mark a count of a sampled kill table as a lower bound.

        Returns:
            The words at least for a sampled table, else nothing.
        """
        return "" if table.complete else "at least "

    @staticmethod
    def _safe(label: str) -> str:
        """Make a label fit in one cell of a Markdown table.

        Returns:
            The label on one line with each bar escaped.
        """
        return " ".join(label.replace("|", "\\|").splitlines())

    @classmethod
    def _answer(cls, score: ArmScore, column: str, answer: AuditAnswer | None, notes: list[str]) -> str:
        """Show one audit answer of a run, and add its note to `notes` so the cell only points to it.

        Returns:
            The cell. A blind run without the answer reads not reported, a control without it stays blank.
        """
        if answer is None:
            return "not reported" if score.kind is ArmKind.BLIND else ""
        word = "yes" if answer.yes else "no"
        if not answer.note:
            return word
        notes.append(cls._safe(f"{len(notes) + 1}. {score.name}, {column.lower()}: {answer.note}"))
        return f"{word} (note {len(notes)})"

    @staticmethod
    def _verdicts(reading: RunReading) -> list[str]:
        """Show the four verdicts of a run. A reason all four wait for is given once.

        Returns:
            The cells.
        """
        found = [reading.valid, reading.keeps, reading.beats, reading.beats_limit]
        if all(verdict.value is None for verdict in found) and len({verdict.reason for verdict in found}) == 1:
            return [found[0].word] + ["pending"] * 3
        return [verdict.word for verdict in found]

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
            bound = self._bound(table)
            spread = bound + ", ".join(f"{value:g}" for value in [min(counts), *middle, max(counts)]) if counts else ""
            lines.append(f"| {size} | {self._safe(table.ref.name)} | {bound}{best[table.ref.name]} | {spread} |")
        return lines

    def _models(self) -> list[str]:
        """Show each model and every pair of models.

        Returns:
            The table lines.
        """
        tables, blind = self._rule.tables.tables, [score for score in self.blind if not score.void]
        summaries = self._rule.summarise(blind)
        unmarked = {s.model: s for s in self._rule.summarise([score for score in blind if not score.marks])}
        marked = {score.model for score in blind if score.marks and score.model}

        # The sentences on strict and partial ranges are shown only where such a range is.
        ranges = [r for s in [*summaries, *unmarked.values()] for r in (*s.spread.values(), *s.strict.values())]
        strict = [self.MODELS_STRICT] if any(s.strict for s in summaries) else []
        void, partial = [self.VOID] if len(blind) < len(self.blind) else [], any(r.partial for r in ranges)
        runs = f"Runs counts every run of the model{' that is not void' if void else ''}, scored or not."
        intro = " ".join([runs, *void, self.MODELS, *strict, *([self.MODELS_PARTIAL] if partial else [])])
        sets = [table.ref.name + ("" if table.complete else " (sampled, at least)") for table in tables]
        head = ["Model", "Runs", "Valid", "Keeps", "Beats a pick", "Pending", *sets]
        rule = "|---|---:|---:|---:|---:|---:|" + "---|" * len(tables)
        lines = ["## Per model", "", intro, ""]
        if self.blind and not blind:
            lines.append("Every blind run is void, so no blind run counts.")
        elif not any(score.model for score in blind):
            lines.append("No blind run has a model. Give the study a registry to label them.")
        else:
            lines += ["| " + " | ".join(head) + " |", rule]
        for summary in summaries:
            lines.append(self._model_row(summary.model, summary))
            if summary.model in marked:
                lines.append(self._model_row(f"{summary.model} without marked runs", unmarked.get(summary.model)))
        pairs = []
        for left, right in combinations(summaries, 2):
            verdict = self._rule.compare(*([b for b in blind if b.model == s.model] for s in (left, right)))
            pairs.append((left, right, verdict, self._rule.pending_reason(verdict), self._spreads(left, right)))
        known = f" {self.PAIRS_KNOWN}" if any("not known yet" in pair[4] for pair in pairs) else ""
        leave = " The pairs use all runs" + (" but the void ones" if void else "") + ", marked runs too."
        leave += " The rows without marked runs give the totals without them."
        lines += ["", "## Model against model", "", self.PAIRS + known + (leave if marked else ""), ""]
        reasons = {pair[3] for pair in pairs if pair[3] is not None}
        shared = reasons.pop() if len(reasons) == 1 else None
        every = "Every pair is pending" if all(pair[3] for pair in pairs) else "Every pending pair waits for this"
        lines += [f"{every}: {shared}.", ""] if shared else []
        said = self._safe(" ".join(" ".join(self._notes.values()).split()))
        said = f". {said}" if said else ""
        for left, right, verdict, reason, spread in pairs:
            shown = verdict if reason is None else "pending" if shared else f"pending: {reason}"
            lines.append(f"* {left.model} against {right.model}: {shown} ({spread}){said}")
        return lines

    def _spreads(self, left: ModelSummary, right: ModelSummary) -> str:
        """Show the spread of two models on every fault set made here, once every run of a model is fully measured.

        Returns:
            The text in brackets after a pair.
        """
        names = [t.ref.name for t in self._rule.deciding]
        exact = {t.ref.name for t in self._rule.deciding if t.complete}
        sides = [{n: s for n, s in m.spread.items() if s.runs == m.runs and not s.partial} for m in (left, right)]
        known = [{n: str(s.width) for n, s in side.items() if n in exact} for side in sides]
        if not any(n in side for n in names for side in known):
            return "spread not known yet"
        a, b = ({n: side.get(n, "not known yet") for n in names} for side in known)
        return "spread " + ", ".join(f"{n} {a[n]} against {b[n]}" for n in names)

    def _model_row(self, label: str, summary: ModelSummary | None) -> str:
        """Show the counts of one model, or of none of its runs when `summary` is None.

        Returns:
            The table line.
        """
        names = [t.ref.name for t in self._rule.tables.tables]
        spread = [self._range(summary, name) if summary and name in summary.spread else "none" for name in names]
        counts = [summary.runs, summary.valid, summary.keeps, summary.beats, summary.pending] if summary else [0] * 5
        return f"| {self._safe(label)} | " + " | ".join([*map(str, counts), *spread]) + " |"

    @staticmethod
    def _range(summary: ModelSummary, name: str) -> str:
        """Show the range of one fault set, with the strict range beside it (Ruling 9).

        Returns:
            The cell. A range over fewer runs than the model has, or with a run not fully measured, says how many.
        """
        spread, strict = summary.spread[name], summary.strict.get(name)
        shown = spread.covering(summary.runs, summary.runs)
        return shown if strict is None else f"{shown} (strict {strict.covering(summary.runs, spread.runs)})"
