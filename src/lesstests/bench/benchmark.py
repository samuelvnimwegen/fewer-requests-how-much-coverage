"""The benchmark: every version of a suite runs as one whole suite, in rounds that take turns between versions."""

import json
import statistics
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Self, cast

from scipy.stats import wilcoxon

from lesstests.api_traffic.api_specification import ApiDescription, ValueItem
from lesstests.api_traffic.request_response import Exchange
from lesstests.bench.versions import SuiteVersion, VersionPlan
from lesstests.checkpoint import JsonCheckpoint
from lesstests.coverage.code import BenchCode
from lesstests.coverage.jacoco import CodeKept, NoServerCoverage, ServerCoverage
from lesstests.coverage.restcov import CoverageSet, RestCov
from lesstests.previous import PreviousResults
from lesstests.record.restcov_logs import RestCovLogFolder
from lesstests.subject.java import JavaTest, SuiteRun
from lesstests.subject.service import Service


class ExchangeSource(Protocol):
    """What the benchmark needs from a proxy: hand over the exchanges seen since the last call."""

    def take(self) -> tuple[list[Exchange], list[str]]:
        """Hand over the exchanges and errors.

        Returns:
            The exchanges in arrival order and the error messages.
        """
        ...


class SuiteRunner(Protocol):
    """Runs a list of tests in one JVM."""

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        """Run the tests together.

        Returns:
            The outcome of each test and the time the JVM took.
        """
        ...


@dataclass(slots=True)
class BenchRun:
    """One whole suite run of one version."""

    version: str
    round: int
    position: int
    seconds: float
    outcomes: dict[str, int]
    requests: int
    errors: int
    coverage: CoverageSet
    values: frozenset[ValueItem]
    finished: bool = True

    @property
    def started(self) -> bool:
        """Whether the suite really ran to its end.

        TestNG and JUnit use error for missing or unknown verdicts. A JVM can send requests before it dies.
        An ordinary failed assertion or skipped test still has a verdict.
        """
        return self.finished and not self.outcomes.get("error", 0)

    def to_dict(self) -> dict[str, Any]:
        """Turn the run into JSON friendly data.

        Returns:
            The run as a dict.
        """
        return {
            "version": self.version,
            "round": self.round,
            "position": self.position,
            "seconds": self.seconds,
            "outcomes": self.outcomes,
            "requests": self.requests,
            "errors": self.errors,
            "coverage": self.coverage.to_list(),
            "values": [value.to_list() for value in sorted(self.values)],
            "finished": self.finished,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a run saved by `to_dict`.

        Returns:
            The run.
        """
        return cls(
            raw["version"],
            raw["round"],
            raw["position"],
            raw["seconds"],
            dict(raw["outcomes"]),
            raw["requests"],
            raw["errors"],
            CoverageSet.from_list(raw["coverage"]),
            frozenset(ValueItem.from_list(value) for value in raw["values"]),
            raw.get("finished", True),
        )


class Benchmark:
    """Runs every version once per round. The order rotates each round, so no version always runs first.

    A run without complete verdicts gets repeated, at most `ATTEMPTS` times. Its record moves to `runs/failed`.
    """

    ATTEMPTS = 3

    def __init__(
        self,
        plan: VersionPlan,
        runner: SuiteRunner,
        proxy: AbstractContextManager[Any],
        log: ExchangeSource,
        service: Service,
        measure: tuple[RestCov, ApiDescription],
        code: ServerCoverage | None = None,
    ) -> None:
        """Wire the parts. The proxy is entered once for the whole benchmark. Without `code`, no JaCoCo agent runs."""
        self._plan = plan
        self._runner = runner
        self._proxy = proxy
        self._log = log
        self._service = service
        self._restcov, self._api = measure
        self._code = code or NoServerCoverage()

    def run(
        self, out: Path, rounds: int, warmup: int = 1, progress: Callable[[BenchRun], None] | None = None
    ) -> list[BenchRun]:
        """Run the rounds and write every run to `out/runs`. Runs already there are kept, so a stopped run resumes.

        Returns:
            Every counted run.
        """
        existing = (out / "runs" / "plan.json").is_file()
        self._claim(out)
        if existing:
            previous = PreviousResults(out)
            for name in ("report.md", "code-coverage.json"):
                previous.keep(out / name)
        schedule: list[tuple[SuiteVersion, int, int, Path, BenchRun | None]] = []
        for number in range(1, rounds + 1):
            for position, version in enumerate(self._order(number), start=1):
                saved = out / "runs" / f"{self.run_name(version.name, number)}.json"
                run = BenchRun.from_dict(json.loads(saved.read_text(encoding="utf-8"))) if saved.exists() else None
                schedule.append((version, number, position, saved, run if run is not None and run.started else None))

        pending = any(run is None for _, _, _, _, run in schedule)
        runs: list[BenchRun] = []
        with self._session(out, warmup) if pending else nullcontext():
            for version, number, position, saved, run in schedule:
                if run is None:
                    run = self._started(version, number, position, out)
                    JsonCheckpoint.write(saved, run.to_dict())
                runs.append(run)
                if progress is not None:
                    progress(run)
        return runs

    @contextmanager
    def _session(self, out: Path, warmup: int) -> Generator[None, None, None]:
        """Warm up once before any new runs and stop the service even on failure."""
        with self._proxy:
            try:
                self._service.start()
                for number in range(1, warmup + 1):
                    self._once(self._plan.original, -number, 0, out)
                yield
            finally:
                self._service.stop()

    def _claim(self, out: Path) -> None:
        """Tie the folder to this plan and to whether the agent runs, so saved runs never mix with other ones.

        A folder from before code coverage has no `agent.json`, and its runs had no agent.

        Raises:
            ValueError: If the folder holds runs of another plan, or runs with the agent switched the other way.
        """
        path = out / "runs" / "plan.json"
        tests = {version.name: [test.id for test in version.tests] for version in self._plan.versions}
        if path.exists() and json.loads(path.read_text(encoding="utf-8")) != tests:
            raise ValueError(f"{out} holds runs of another plan. Pick a new --out")
        agent = out / "runs" / "agent.json"
        if path.exists():
            before = json.loads(agent.read_text(encoding="utf-8"))["code_coverage"] if agent.exists() else False
            if before != self._code.on:
                said = "with" if before else "without"
                raise ValueError(f"{out} holds runs {said} the JaCoCo agent. Pick a new --out")
        path.parent.mkdir(parents=True, exist_ok=True)
        # A plan without an agent marker means an old run without JaCoCo. Publish the plan last.
        JsonCheckpoint.write(agent, {"code_coverage": self._code.on}, indent=None)
        JsonCheckpoint.write(path, tests)

    @staticmethod
    def repeated(out: Path, rounds: int | None = None) -> int:
        """Count the runs that had to be repeated because their suite timed out or lacked a test verdict.

        Returns:
            The number of failed attempts on disk.
        """
        failed = (out / "runs" / "failed").glob("*.json")
        if rounds is None:
            return sum(1 for _ in failed)
        prefixes = tuple(f"round-{number}-" for number in range(1, rounds + 1))
        return sum(path.name.startswith(prefixes) for path in failed)

    def _started(self, version: SuiteVersion, number: int, position: int, out: Path) -> BenchRun:
        """Run a version until its suite finishes, keeping every failed attempt.

        Returns:
            The first complete run, or the last attempt when none did.
        """
        name = self.run_name(version.name, number)
        saved = out / "runs" / f"{name}.json"
        if saved.exists():
            self._archive(out, name, saved)
        run = self._once(version, number, position, out)
        for _ in range(1, self.ATTEMPTS):
            if run.started:
                break
            JsonCheckpoint.write(saved, run.to_dict())
            self._archive(out, name, saved)
            run = self._once(version, number, position, out)
        return run

    @staticmethod
    def _archive(out: Path, name: str, saved: Path) -> None:
        """Move a failed run and its reports aside before a retry, continuing the numbering across resumes."""
        folder = out / "runs" / "failed"
        folder.mkdir(parents=True, exist_ok=True)
        reports = out / "testng" / name
        attempt = 1
        while True:
            failed = folder / f"{name}-attempt-{attempt}.json"
            target = reports.with_name(f"{name}-failed-{attempt}")
            if not failed.exists() and not target.exists():
                break
            attempt += 1
        if reports.exists():
            reports.rename(target)
        saved.rename(failed)

    def _order(self, number: int) -> list[SuiteVersion]:
        versions = self._plan.versions
        shift = (number - 1) % len(versions)
        return versions[shift:] + versions[:shift]

    def _once(self, version: SuiteVersion, number: int, position: int, out: Path) -> BenchRun:
        self._service.reset()
        self._code.clear()

        # A late answer from the previous run must not end up in this one.
        self._log.take()
        name = self.run_name(version.name, number)
        result = self._runner.run_suite(version.tests, f"testng/{name}")
        exchanges, errors = self._log.take()
        self._code.dump(self.dump_path(out, name))
        logs = RestCovLogFolder(out / "logs" / name).write(exchanges)
        coverage = self._restcov.measure(logs, out / "restcov" / name).items()
        return BenchRun(
            version.name,
            number,
            position,
            result.seconds,
            dict(Counter(outcome.value for outcome in result.outcomes.values())),
            len(exchanges),
            len(errors),
            coverage,
            self._api.values(exchanges),
            result.finished,
        )

    @staticmethod
    def dump_path(out: Path, name: str) -> Path:
        """Find the JaCoCo dump of one run.

        Returns:
            The file path.
        """
        return out / "code-coverage" / f"{name}.exec"

    @classmethod
    def dumps(cls, out: Path, runs: list[BenchRun]) -> dict[tuple[str, int], Path]:
        """Find the JaCoCo dumps of the counted runs.

        Returns:
            The dump of each version and round.

        Raises:
            FileNotFoundError: If a run has none.
        """
        found = {}
        for run in runs:
            path = cls.dump_path(out, cls.run_name(run.version, run.round))
            if not path.exists():
                raise FileNotFoundError(f"Round {run.round} of {run.version} has no code coverage dump at {path}")
            found[run.version, run.round] = path
        return found

    @staticmethod
    def run_name(version: str, number: int) -> str:
        """Name a run the same way for its saved record, its logs and its TestNG folder. Warmups count down from -1.

        Returns:
            A name like `round-3-select-merge` or `warmup-1`.
        """
        if number < 0:
            return f"warmup-{-number}"
        return f"round-{number}-{version.lower().replace(' + ', '-').replace(' ', '-')}"


class BenchReport:
    """Turns the runs into the result table: tests, requests, runtime and the coverage each version kept.

    Kept coverage compares a run with the Original run of the same round, so a change of the live API between
    rounds hits both sides.
    """

    def __init__(
        self, plan: VersionPlan, runs: list[BenchRun], repeated: int = 0, code: BenchCode | None = None
    ) -> None:
        """Keep the plan, the counted runs, how many runs had to be repeated, and the server code each run kept.

        Raises:
            ValueError: If a counted run timed out or lacks a verdict.
        """
        broken = [f"round {run.round} {run.version}" for run in runs if not run.started]
        if broken:
            raise ValueError(f"These runs failed to finish or never started: {', '.join(broken)}")
        self._plan = plan
        self._runs = runs
        self._repeated = repeated
        self._code = code

    def markdown(self) -> str:
        """Write the report.

        Returns:
            The report as Markdown.
        """
        rounds = sorted({run.round for run in self._runs})
        reason = "timed out or lacked a test verdict" if self._repeated else "never started"
        lines = [
            "# Benchmark",
            "",
            f"{len(rounds)} rounds. Every version ran once per round as one whole suite in one JVM, in an order that "
            "rotates each round. Runtime is the wall clock of that JVM. Kept coverage counts the items of the "
            "Original run of the same round that this run also reached, as a median over the rounds. "
            f"{self._repeated} runs were repeated because their suite {reason}.",
            "",
        ]
        columns = ["Version", "Tests", "Requests", "Runtime median (min to max)", "Runtime vs Original", "Passed"]
        columns += ["RESTCov items kept", "Value items kept"]
        if self._code is not None:
            lines[-2] += (
                " Lines, branches and methods kept compare the server code the JaCoCo agent saw with the Original run "
                "of the same round too, leaving out the code the server runs on its own."
            )
            columns += [f"{kind.capitalize()} kept" for kind in CodeKept.KINDS]
        lines += ["| " + " | ".join(columns) + " |", "|---|" + "---:|" * (len(columns) - 1)]
        for version in self._plan.versions:
            lines.append(self._row(version, rounds))
        lines += ["", *self._significance(rounds)]
        if self._code is not None:
            lines += ["", self._against_recording(self._code)]
        return "\n".join(lines) + "\n"

    def _code_cells(self, code: BenchCode, version: SuiteVersion, rounds: list[int]) -> list[str]:
        """Write the median share of the Original run's code that this version kept over the rounds.

        Returns:
            One cell per kind.
        """
        kept = [code.runs[version.name, number] for number in rounds if (version.name, number) in code.runs]
        if not kept:
            return ["" for _ in CodeKept.KINDS]
        return [
            f"{statistics.median(run.share(kind) for run in kept):.1%} of "
            f"{self._totals([run.reference.of(kind) for run in kept])}"
            for kind in CodeKept.KINDS
        ]

    @staticmethod
    def _against_recording(code: BenchCode) -> str:
        """Say what share of the recording's code the Original runs reached as one whole suite.

        Returns:
            One line.
        """
        kept = list(code.recording.values())
        shares = ", ".join(
            f"{statistics.median(run.share(kind) for run in kept):.1%} of the {kept[0].reference.of(kind)} {kind}"
            for kind in CodeKept.KINDS
        )
        return f"Against the recording, where every test ran alone, the Original runs reached a median of {shares}."

    def _row(self, version: SuiteVersion, rounds: list[int]) -> str:
        runs = self._of(version.name)
        seconds = [run.seconds for run in runs]
        requests = statistics.median(run.requests for run in runs)
        passed = statistics.median(run.outcomes.get("passed", 0) for run in runs)
        kept, kept_values = [], []
        totals, value_totals = [], []
        change = []
        for number in rounds:
            run, original = self._at(version.name, number), self._at(VersionPlan.ORIGINAL, number)
            if run is None or original is None:
                continue
            kept.append(self._share(run.coverage.items, original.coverage.items))
            kept_values.append(self._share(run.values, original.values))
            totals.append(len(original.coverage.items))
            value_totals.append(len(original.values))
            change.append((run.seconds - original.seconds) / original.seconds)
        runtime = f"{statistics.median(seconds):.1f} s ({min(seconds):.1f} to {max(seconds):.1f})"
        versus = "" if version.name == VersionPlan.ORIGINAL else f"{statistics.median(change):+.1%}"
        cells = [version.name, str(len(version.tests)), f"{requests:g}", runtime, versus, f"{passed:g}"]
        cells += [
            f"{statistics.median(kept):.1%} of {self._totals(totals)}",
            f"{statistics.median(kept_values):.1%} of {self._totals(value_totals)}",
        ]
        if self._code is not None:
            cells += self._code_cells(self._code, version, rounds)
        return "| " + " | ".join(cells) + " |"

    @staticmethod
    def _totals(counts: list[int]) -> str:
        """Show the range when the Original reached different totals across rounds.

        Returns:
            One total or the smallest and largest totals.
        """
        low, high = min(counts), max(counts)
        return str(low) if low == high else f"{low} to {high}"

    def _significance(self, rounds: list[int]) -> list[str]:
        """Test with the paired Wilcoxon signed rank test whether a version is faster than another.

        Every smaller version faces the Original, and Select + Merge also faces Select when the plan has it, since
        that pair shows what merging adds on top of dropping tests.

        Returns:
            One line per pair.
        """
        names = [version.name for version in self._plan.versions]
        pairs = [(name, VersionPlan.ORIGINAL) for name in names[1:]]
        if VersionPlan.SELECT_MERGE in names:
            pairs.append((VersionPlan.SELECT_MERGE, VersionPlan.SELECT))
        return [self._compare(faster, slower, rounds) for faster, slower in pairs]

    def _compare(self, version: str, other: str, rounds: list[int]) -> str:
        """Compare the runtimes of two versions round by round.

        Returns:
            One line with the rounds won, the median change and the p value.
        """
        pairs = [
            (run.seconds, base.seconds)
            for number in rounds
            if (run := self._at(version, number)) and (base := self._at(other, number))
        ]
        if len(pairs) < 5:
            return f"{version} against {other}: too few rounds for a test."
        differences = [a - b for a, b in pairs]
        # If every pair ties, every choice of signs gives the observed rank sum.
        pvalue = cast(float, wilcoxon(differences, alternative="less")[1]) if any(differences) else 1.0
        change = statistics.median((a - b) / b for a, b in pairs)
        return (
            f"{version} against {other}: faster in {sum(a < b for a, b in pairs)} of {len(pairs)} rounds, "
            f"median change {change:+.1%}, Wilcoxon signed rank p = {float(pvalue):.4f}."
        )

    def _of(self, version: str) -> list[BenchRun]:
        return [run for run in self._runs if run.version == version]

    def _at(self, version: str, number: int) -> BenchRun | None:
        return next((run for run in self._runs if run.version == version and run.round == number), None)

    @staticmethod
    def _share(kept: frozenset[Any], full: frozenset[Any]) -> float:
        return len(kept & full) / len(full) if full else 1.0
