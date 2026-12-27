"""Compares the Selected suites with Random ones on a recording and writes the report."""

import json
import shutil
import statistics
import tarfile
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.bench.versions import VersionPlanner
from lesstests.coverage.code import RecordingCode
from lesstests.coverage.jacoco import CodeKept
from lesstests.coverage.restcov import CoverageSet, Criterion, RestCov, SuiteCoverage
from lesstests.coverage.traffic import TrafficCoverage
from lesstests.previous import PreviousResults
from lesstests.privacy import private_file, write_private
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select.baselines import DEFAULT_BASELINES, Baseline, BaselineCatalog, FastPlusPlus, Greedy
from lesstests.select.filling import FewestRequests, FillingRule, FillPool, FloorFill
from lesstests.select.named import NamedSuite, NamedSuites
from lesstests.select.prerequisites import Prerequisites
from lesstests.select.selection import (
    Budget,
    CoverageMatrix,
    CoverageSelector,
    CoverBudget,
    CoverOptions,
    RandomSelector,
)
from lesstests.select.tied import TiedPicks
from lesstests.subject.java import JavaTest, Outcome


class SelectionLogs:
    """Keep the exact input of each successful RESTCov check in one file."""

    @staticmethod
    def prepare(out: Path) -> None:
        """Keep older budgets and their reports separate from the current selection."""
        if (out / "selection.json").is_file():
            previous = PreviousResults(out)
            for name in ("selection.json", "report.md", "code-lost.md", "logs", "restcov"):
                previous.keep(out / name)

    @staticmethod
    def pack(logs: Path) -> None:
        """Publish the archive before removing the copies. Leave the recording itself alone."""
        with TemporaryDirectory(dir=logs.parent) as folder:
            archive = Path(folder) / f"{logs.name}.tar.gz"
            private_file(archive).close()
            with tarfile.open(archive, "w:gz", compresslevel=1) as output:
                output.add(logs, arcname=logs.name)
            archive.replace(logs.parent / archive.name)
        shutil.rmtree(logs)


@dataclass(frozen=True, slots=True)
class RedTests:
    """The tests that did not pass alone, and the RESTCov items that no passing test reaches."""

    tests: frozenset[JavaTest]
    alone: CoverageSet

    @classmethod
    def of(cls, records: list[RecordedTest], coverage: SuiteCoverage) -> Self:
        """Split a recording by outcome.

        Returns:
            The red tests with the items only they reach.
        """
        green = [record.test for record in records if record.outcome is Outcome.PASSED]
        return cls(frozenset(coverage.per_test).difference(green), coverage.full - coverage.of(green))

    def kept(self, tests: list[JavaTest], coverage: CoverageSet) -> dict[str, int]:
        """Count what a smaller suite keeps of both.

        Returns:
            The red tests and the items only red tests reach.
        """
        return {"tests": len(self.tests.intersection(tests)), "items": len(self.alone.items & coverage.items)}


@dataclass(frozen=True, slots=True)
class SmallerSuite:
    """One smaller version of a suite and what it lost against the full suite."""

    version: str
    budget: Budget | CoverBudget
    draw: int
    tests: list[JavaTest]
    coverage: CoverageSet
    requests: int
    code: CodeKept | None = None
    floor_size: int | None = None
    red: dict[str, int] | None = None
    traffic: dict[str, int] | None = None

    @property
    def name(self) -> str:
        """Name the version for its folders, like `selected-75-0` or `random-50-12`."""
        return f"{self.version}-{self.budget.label.rstrip('%')}-{self.draw}"

    def lost(self, full: CoverageSet) -> dict[str, int]:
        """Count the items the full suite reaches and this version misses, per criterion and in total.

        Returns:
            The lost items per criterion, plus `all`.
        """
        missing = full - self.coverage
        return {**missing.counts(), "all": len(missing)}

    def to_dict(self, full: CoverageSet) -> dict[str, Any]:
        """Turn the version into JSON friendly data.

        Returns:
            The version as a dict.
        """
        return {
            "version": self.version,
            "budget": self.budget.share,
            "draw": self.draw,
            "kept": len(self.tests),
            "requests": self.requests,
            "covered": {**self.coverage.counts(), "all": len(self.coverage)},
            "lost": self.lost(full),
            **({"code": self.code.to_dict()} if self.code else {}),
            **(
                {"floor_size": self.floor_size, "applied_rule": FewestRequests.name}
                if self.floor_size is not None
                else {}
            ),
            **({"red": self.red} if self.red is not None else {}),
            **({"traffic": self.traffic} if self.traffic is not None else {}),
            "tests": [test.id for test in self.tests],
        }


class SelectionStudy:
    """The RQ2 comparison without new runs. Random and Selected only drop tests, so the recording is enough.

    Every smaller suite is measured twice: by joining the items of its tests, and by RESTCov on its joined logs.
    The study stops if the two ever differ.
    """

    def __init__(
        self,
        recording: Recording,
        coverage: SuiteCoverage,
        restcov: RestCov,
        budgets: Sequence[Budget | CoverBudget],
        draws: int,
        seed: int,
        passing_only: bool = False,
        code: RecordingCode | None = None,
        baselines: Sequence[Baseline] = DEFAULT_BASELINES,
        filling_rule: type[FillingRule] = FewestRequests,
        parameter_values: bool = False,
        traffic: TrafficCoverage | None = None,
        prerequisites: Prerequisites | None = None,
    ) -> None:
        """Set up the study. With `passing_only`, every suite uses tests that passed alone.

        With `code`, every smaller suite also gets the server code it keeps, and Selected the methods it lost.
        With `parameter_values`, Selected also keeps parameter value items. They are always counted when present.
        With `traffic`, Selected counts every traffic item as one more item to keep.

        Raises:
            ValueError: If budgets share a label, baselines share a name or a baseline uses the reserved name
                selected, or if the tied picks are asked for with a filling rule other than fewest-requests,
                or if parameter values should be kept but were not counted.
        """
        labels = [budget.label for budget in budgets]
        if len(set(labels)) != len(labels):
            raise ValueError(f"Every budget needs its own label, got {', '.join(labels)}")
        names = [baseline.name for baseline in baselines]
        if "selected" in names or len(set(names)) != len(names):
            raise ValueError("Baseline names must be unique and cannot be selected")
        if parameter_values and not coverage.has_values:
            raise ValueError("Selected cannot keep parameter values, because they were not counted")

        # A floor rule fills its free places by an aim of its own, which the three counts of a tied pick do not hold.
        if filling_rule is not FewestRequests and any(isinstance(baseline, TiedPicks) for baseline in baselines):
            raise ValueError(
                f"The tied picks hold the program of {FewestRequests.name} only. "
                f"Drop the baseline {TiedPicks.name} or the filling rule {filling_rule.name}"
            )
        self._recording = recording
        self._coverage = coverage
        self._restcov = restcov
        self._budgets = budgets
        self._prerequisites = prerequisites
        if prerequisites and (draws or filling_rule is not FewestRequests):
            raise ValueError("Prerequisites support Selected only with zero draws and fewest-requests")
        self._draws = draws
        self._seed = seed
        self._passing_only = passing_only
        self._code = code
        self._filling_rule = filling_rule
        self._baselines = () if prerequisites else tuple(baselines)
        self._traffic = traffic
        self._parameter_values = parameter_values

        # Without the option the picks see the seven RESTCov criteria only, so they stay as they always were.
        self._picking = coverage if parameter_values else coverage.only(Criterion.restcov())

    def run(self, out: Path) -> list[SmallerSuite]:
        """Build every smaller suite, measure it and write the results to `out`.

        Returns:
            The smaller suites.
        """
        SelectionLogs.prepare(out)
        records = self._recording.records_for_coverage()
        requests = {record.test: record.requests for record in records}
        pool = [record.test for record in records if record.outcome is Outcome.PASSED or not self._passing_only]
        needs = self._prerequisites
        if needs:
            pool = needs.eligible(pool)
        matrix = CoverageMatrix(self._picking, requests, pool, self._traffic, needs.edges(pool) if needs else ())
        rule = self._filling_rule(
            FillPool(matrix, self._picking, requests, {r.test: r for r in records}, self._recording, self._seed)
        )
        suites: list[SmallerSuite] = []
        for budget in self._budgets:
            if isinstance(budget, Budget):
                selected = budget.pick(matrix, self._picking, requests, rule.select)
            else:
                selected = budget.pick(matrix, self._picking, requests)
            suite = self._build("selected", selected, budget, 0, requests, out)
            if isinstance(budget, Budget) and isinstance(rule, FloorFill) and len(selected) < len(rule.floor):
                suite = replace(suite, floor_size=len(rule.floor))
            suites.append(suite)
            for draw in range(1, self._draws + 1):
                seed = RandomSelector.seed_for(self._seed, budget, draw)
                for baseline in self._baselines:
                    if baseline.seeded or draw == 1:
                        tests = self._draw(baseline, matrix, selected, seed, f"budget {budget.label}, draw {draw}")
                        suites.append(self._build(baseline.name, tests, budget, draw, requests, out))
        if self._code is not None:
            suites = self._with_code(self._code, [record.test for record in records], suites)
        red = RedTests.of(records, self._coverage.only(Criterion.restcov()))
        suites = [
            replace(
                suite,
                red=red.kept(suite.tests, suite.coverage),
                traffic=self._traffic.counts(suite.tests) if self._traffic is not None else None,
            )
            for suite in suites
        ]
        full = {"red": red.kept(sorted(requests), self._coverage.full)}
        if self._traffic is not None:
            full["traffic"] = self._traffic.counts(sorted(requests))
        greedy = any(isinstance(baseline, Greedy) for baseline in self._baselines)
        named = NamedSuites(matrix, self._coverage, requests).build(greedy)
        for suite in named:
            self._check(suite.name, suite.tests, suite.coverage, out)
        self._write(out, len(records), sum(requests.values()), len(pool), suites, full, named)
        return suites

    @staticmethod
    def _draw(
        baseline: Baseline, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int, place: str
    ) -> list[JavaTest]:
        """Draw one comparison suite. A failed draw names its budget and draw, which the baseline does not know.

        Returns:
            The suite.

        Raises:
            RuntimeError: If the baseline fails. No draw is skipped.
        """
        try:
            return baseline.draw(matrix, selected, seed)
        except (ValueError, RuntimeError) as error:
            raise RuntimeError(f"The {baseline.name} pick of {place} failed. {error}") from error

    @staticmethod
    def _with_code(code: RecordingCode, full: list[JavaTest], suites: list[SmallerSuite]) -> list[SmallerSuite]:
        """Count the server code of every smaller suite in one go, and list what Selected lost.

        Returns:
            The suites with their code.
        """
        listed = frozenset(suite.name for suite in suites if suite.version == CoverageSelector().name)
        kept = code.kept({suite.name: suite.tests for suite in suites}, full, listed)
        return [replace(suite, code=kept[suite.name]) for suite in suites]

    def _build(
        self,
        name: str,
        tests: list[JavaTest],
        budget: Budget | CoverBudget,
        draw: int,
        requests: dict[JavaTest, int],
        out: Path,
    ) -> SmallerSuite:
        joined = self._coverage.of(tests)
        suite = SmallerSuite(name, budget, draw, tests, joined, sum(requests[test] for test in tests))
        self._check(suite.name, tests, joined, out)
        return suite

    def _check(self, name: str, tests: list[JavaTest], joined: CoverageSet, out: Path) -> None:
        """Measure a suite with RESTCov on its own logs. A suite without tests has no logs to measure.

        Raises:
            ValueError: If RESTCov counts other items than the tests reach together.
        """
        if not tests:
            return
        logs = self._recording.gather_logs(tests, out / "logs" / name)
        if self._restcov.measure(logs, out / "restcov" / name).items() != joined.only(Criterion.restcov()):
            raise ValueError(f"RESTCov and the joined items differ for {name}")
        SelectionLogs.pack(logs)

    def _write(
        self,
        out: Path,
        records_count: int,
        requests: int,
        pool: int,
        suites: list[SmallerSuite],
        whole: dict[str, dict[str, int]],
        named: list[NamedSuite],
    ) -> None:
        """Save the study. `whole` holds what the full suite has of the red tests and of each traffic family."""
        full = self._coverage.full
        texts = [baseline.texts.kind for baseline in self._baselines if isinstance(baseline, FastPlusPlus)]
        result = {
            "tests": records_count,
            "requests": requests,
            "pool": pool,
            "passing_only": self._passing_only,
            "seed": self._seed,
            "filling_rule": self._filling_rule.name,
            "parameter_values": self._parameter_values,
            "draws": self._draws,
            "totals": self._coverage.totals,
            "full": {**full.counts(), "all": len(full)},
            **({"fast_text": texts[0]} if texts else {}),
            **whole,
            "versions": [suite.to_dict(full) for suite in suites],
            "named": [suite.to_dict(full) for suite in named],
        }
        if needs := self._prerequisites:
            result["prerequisites"] = needs.to_dict()
            for entry, version in zip(result["versions"], suites, strict=True):
                entry["failed_alone"] = needs.count(version.tests)
            for entry, pick in zip(result["named"], named, strict=True):
                entry["failed_alone"] = needs.count(pick.tests)
        out.mkdir(parents=True, exist_ok=True)
        write_private(out / "selection.json", json.dumps(result, indent=1))
        report = StudyReport(result)
        write_private(out / "report.md", report.markdown())
        lost = out / "code-lost.md"
        lost.unlink(missing_ok=True)
        if report.has_code:
            write_private(lost, report.code_lost())


class CoverStudy:
    """Measure the minimum cover against the full recording."""

    def __init__(
        self, recording: Recording, coverage: SuiteCoverage, restcov: RestCov, code: RecordingCode | None
    ) -> None:
        """Keep the inputs used for selection and independent measurement."""
        self._recording = recording
        self._coverage = coverage
        self._restcov = restcov
        self._code = code

    def run(
        self, out: Path, options: CoverOptions, passing_only: bool, prerequisites: Prerequisites | None = None
    ) -> None:
        """Write the chosen tests and verify their joined coverage against RESTCov.

        Raises:
            ValueError: If RESTCov disagrees with the predicted cover.
        """
        meta = self._recording.meta()
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        original = (self._coverage, self._recording.records_for_coverage())
        plan = VersionPlanner(api, original, self._recording.failures()).plan(options, passing_only, prerequisites)
        selected = plan.versions[1]
        SelectionLogs.prepare(out)
        logs = self._recording.gather_logs(selected.tests, out / "logs" / "cover")
        if selected.tests and self._restcov.measure(logs, out / "restcov" / "cover").items() != selected.coverage:
            raise ValueError("RESTCov and the joined items differ for Select")
        SelectionLogs.pack(logs)
        if self._code is not None:
            self._code.annotate(plan)
        groups = {version.name: version.to_dict() for version in plan.versions}
        result = {**plan.settings(), "passing_only": passing_only, "groups": groups}
        write_private(out / "selection.json", json.dumps(result, indent=1))
        write_private(out / "report.md", plan.markdown())
        (out / "code-lost.md").unlink(missing_ok=True)


class StudyReport:
    """Turns `selection.json` into a short Markdown table of coverage lost per budget."""

    _LABELS = {
        Criterion.PATH: "Paths",
        Criterion.OPERATION: "Operations",
        Criterion.PARAMETER: "Parameters",
        Criterion.REQUEST_TYPE: "Request types",
        Criterion.RESPONSE_TYPE: "Response types",
        Criterion.STATUS: "Status codes",
        Criterion.STATUS_CLASS: "Status classes",
        Criterion.PARAMETER_VALUE: "Parameter values",
    }

    def __init__(self, result: dict[str, Any]) -> None:
        """Keep the parsed results."""
        self._result = result

    def markdown(self) -> str:
        """Write the report.

        Returns:
            The report as Markdown.
        """
        shown = [criterion for criterion in self._LABELS if criterion.value in self._counted]
        columns = [*(self._LABELS[criterion] for criterion in shown), "All", "Requests"]
        keys = [*(criterion.value for criterion in shown), "all"]
        full = [str(self._result["full"][key]) for key in keys] + [str(self._result["requests"])]
        comparison = (
            "Selected includes the listed prerequisites in each budget. Check execution order before running."
            if "prerequisites" in self._result
            else f"Random shows the mean over {self._result['draws']} draws, with the lowest and highest draw. "
            "Length matched random keeps the same number of tests at each exact request count as Selected."
            + self._baseline_notes()
        )
        lines = [
            "# Coverage lost per budget",
            "",
            f"{self._result['tests']} tests, of which {self._result['pool']} could be picked. "
            "The full suite row counts the items the suite covers. Every other row counts the items that version "
            f"loses against the full suite. Requests counts what the kept tests send. {comparison}",
            "",
            f"Selected filling rule: {self._result.get('filling_rule', 'fewest-requests')}. {self._program}",
            "",
            "| Budget | Kept | Version | " + " | ".join(columns) + " |",
            "|---|---:|---|" + "---:|" * len(columns),
            f"| 100% | {self._result['tests']} | Full suite | " + " | ".join(full) + " |",
        ]
        for label, selected, baselines in self._by_budget():
            lost = [str(selected["lost"][key]) for key in keys] + [str(selected["requests"])]
            name = "Selected"
            if "floor_size" in selected:
                name += f" ({selected['applied_rule']}, eligible pool cover needs {selected['floor_size']} tests)"
            lines.append(f"| {label} | {selected['kept']} | {name} | " + " | ".join(lost) + " |")
            for baseline, drawn in baselines.items():
                name = self._row_name(baseline, drawn, selected)
                counts = [[version["lost"][key] for version in drawn] for key in keys]
                counts.append([version["requests"] for version in drawn])
                plain = baseline in BaselineCatalog.ONE_PICK
                spread = [str(values[0]) if plain else self._spread(values) for values in counts]
                lines.append(f"| {label} | {selected['kept']} | {name} | " + " | ".join(spread) + " |")
        if self._result.get("named"):
            lines += ["", *NamedSuites.table(self._result["named"], {key: self._LABELS[key] for key in shown})]
        if "prerequisites" in self._result:
            lines += ["", "## Kept tests that did not pass alone", "", "| Pick | Tests |", "|---|---:|"]
            lines += [f"| {label} | {version['failed_alone']} |" for label, version, _ in self._by_budget()]
            lines += [f"| {v['suite']} | {v['failed_alone']} |" for v in self._result["named"]]
        if self._result.get("red", {}).get("items") or "traffic" in self._result:
            lines += ["", *self._red_table()]
        if self.has_code:
            lines += ["", *self._code_table()]
        return "\n".join(lines) + "\n"

    def _red_table(self) -> list[str]:
        """Write what each version keeps of the red tests and of each traffic family.

        Returns:
            The table lines.
        """
        whole, families = self._result["red"], self._result.get("traffic", {})
        columns = ["Red tests", "Items only red tests reach"]
        columns += [f"{name.capitalize()} {word}" for name in families for word in ("kept", "lost")]
        full = [str(whole["tests"]), str(whole["items"]), *(cell for count in families.values() for cell in (count, 0))]
        lines = [
            "## What the red tests show",
            "",
            (
                "A red test did not pass in the recording. "
                if "prerequisites" in self._result
                else "A red test did not pass alone. "
            )
            + "The second column counts the RESTCov items of the full suite that no "
            "passing test reaches. Every row counts what that version keeps.",
            "",
            "| Budget | Kept | Version | " + " | ".join(columns) + " |",
            "|---|---:|---|" + "---:|" * len(columns),
            f"| 100% | {self._result['tests']} | Full suite | " + " | ".join(map(str, full)) + " |",
        ]
        for label, selected, baselines in self._by_budget():
            rows = {"selected": [selected], **baselines}
            for name, versions in rows.items():
                counts = [[v["red"]["tests"] for v in versions], [v["red"]["items"] for v in versions]]
                for family, count in families.items():
                    kept = [v["traffic"][family] for v in versions]
                    counts += [kept, [count - value for value in kept]]
                plain = name == "selected" or name in BaselineCatalog.ONE_PICK
                cells = [str(values[0]) if plain else self._spread(values) for values in counts]
                name = "Selected" if name == "selected" else self._row_name(name, versions, selected)
                lines.append(f"| {label} | {selected['kept']} | {name} | " + " | ".join(cells) + " |")
        return lines

    def _baseline_notes(self) -> str:
        """Explain the Greedy, FAST++ and tied pick rows, when the study ran them.

        Returns:
            One sentence per baseline, or nothing.
        """
        names = {version["version"] for version in self._result["versions"]}
        kind = self._result.get("fast_text")
        greedy = " Greedy is one pick per budget, so it shows plain numbers." if Greedy.name in names else ""
        fast = f" FAST++ spreads its picks over the {kind} of the tests and reads no coverage." if kind else ""
        tied = (
            " Tied picks are other suites that are exactly as good as Selected: as many tests, as many items and as "
            "many requests. Their draws are not spread evenly over all such suites."
            if TiedPicks.name in names
            else ""
        )
        return greedy + fast + tied

    @property
    def _counted(self) -> set[str]:
        """The criteria the study counted. Parameter values show only when they were counted."""
        totals = self._result.get("totals") or {}
        values = Criterion.PARAMETER_VALUE.value
        return {criterion.value for criterion in Criterion.restcov()} | ({values} if values in totals else set())

    @property
    def _program(self) -> str:
        """Say which items the program of Selected keeps."""
        if self._result.get("parameter_values"):
            return "Selected keeps the items of all eight criteria, parameter values included."
        if Criterion.PARAMETER_VALUE.value in self._counted:
            return "Selected keeps the seven RESTCov criteria. Parameter values are counted, not kept."
        return "Selected keeps the seven RESTCov criteria."

    @property
    def has_code(self) -> bool:
        """Whether the versions carry server code coverage."""
        return any("code" in version for version in self._result["versions"])

    def _code_table(self) -> list[str]:
        """Write the server code each version keeps of the full suite.

        Returns:
            The table lines.
        """
        versions = self._result["versions"]
        reference = CodeKept.from_dict(versions[0]["code"]).reference
        full = [str(reference.of(kind)) for kind in CodeKept.KINDS]
        yardstick = any("code_ceiling" in version for version in versions)
        extra = " Ceiling lines | Gap closed | Solver |" if yardstick else ""
        blanks = "  |  |  |" if yardstick else ""
        lines = [
            "## Server code kept per budget",
            "",
            "Counted by JaCoCo on the server, without the code the server runs on its own when no test runs. The full "
            "suite row counts what all tests cover. Every other row gives the share of that the version keeps. "
            "Classes lost counts the classes where Selected reaches none of the methods the full suite reached, and "
            "`code-lost.md` names them and every lost method. Rank counts Selected and all draws. "
            "Rank 1 keeps the most code. Ties share the better rank.",
            "",
            "| Budget | Kept | Version | Lines | Branches | Methods | Classes lost | Methods lost |" + extra,
            "|---|---:|---|---:|---:|---:|---:|---:|" + ("---:|---:|---|" if yardstick else ""),
            f"| 100% | {self._result['tests']} | Full suite | " + " | ".join(full) + " |  |  |" + blanks,
        ]
        for label, selected, baselines in self._by_budget():
            code = CodeKept.from_dict(selected["code"])
            kept = [f"{code.share(kind):.1%}" for kind in CodeKept.KINDS]
            kept += [str(len(code.lost_classes)), str(len(code.lost_methods))]
            if yardstick:
                kept += self._ceiling_cells(selected)
            lines.append(f"| {label} | {selected['kept']} | Selected | " + " | ".join(kept) + " |")
            for baseline, drawn in baselines.items():
                name = self._row_name(baseline, drawn, selected)
                codes = [CodeKept.from_dict(version["code"]) for version in drawn]
                spread = [
                    f"{codes[0].share(kind):.1%}"
                    if baseline in BaselineCatalog.ONE_PICK
                    else self._share_spread([draw.share(kind) for draw in codes], code.share(kind))
                    for kind in CodeKept.KINDS
                ]
                lines.append(f"| {label} | {selected['kept']} | {name} | " + " | ".join(spread) + " |  |  |" + blanks)
        if yardstick:
            lines += [
                "",
                "The ceiling picks on server lines. It is a white box yardstick and never part of the method. "
                "Gap closed is `(Selected - Random) / (Ceiling - Random)`, using line counts and the Random mean. "
                "At a time limit the range uses the best suite found and the whole line upper bound. "
                "With no draws or no gap it is n/a. "
                "The solver bounds, gaps, times and minimum covers are in selection.json.",
            ]
        if plan := self._result.get("plan_select"):
            mean = plan["random_mean"]
            cells = [str(len(plan["tests"])), str(plan["selected_lines"]), "n/a" if mean is None else f"{mean:.1f}"]
            lines += [
                "",
                "## Select from the saved plan",
                "",
                "| Tests | Selected lines | Random mean | Ceiling lines | Gap closed | Solver |",
                "|---:|---:|---:|---:|---:|---|",
                "| " + " | ".join(cells + self._ceiling_cells(plan)) + " |",
            ]
        if covers := self._result.get("minimum_code_covers"):
            lines += [
                "",
                "## Fewest tests for each line target",
                "",
                "| Target | Tests | Lines | Solver | Lower bound in tests |",
                "|---:|---:|---:|---|---:|",
            ]
            for share, cover in covers.items():
                lines.append(
                    f"| {100 * float(share):g}% | {len(cover['tests'])} | {cover['lines']} | "
                    f"{cover['status']} | {cover['bound']} |"
                )
        return lines

    @staticmethod
    def _ceiling_cells(row: dict[str, Any]) -> list[str]:
        """Format the feasible line count and the proof available.

        Returns:
            The ceiling, gap closed and solver cells.
        """
        ceiling = row["code_ceiling"]
        gap = row["gap_closed"]
        text = "n/a" if gap is None else f"{gap:.1%}"
        status = ceiling["status"]
        if status.startswith("time limit") or status == "feasible fallback":
            status += f" (upper bound {ceiling['bound']:g}, gap {ceiling['gap']:.1%})"
            endpoint = row["gap_closed_at_bound"]
            if endpoint is not None and gap is not None:
                text = f"{min(endpoint, gap):.1%} to {max(endpoint, gap):.1%}"
            elif endpoint is not None:
                text = f"n/a at incumbent, {endpoint:.1%} at bound"
        return [str(ceiling["lines"]), text, status]

    def code_lost(self) -> str:
        """List the classes and methods each Selected version lost against the full suite.

        Returns:
            The list as Markdown.
        """
        lines = ["# Server code Selected lost", ""]
        for label, selected, _ in self._by_budget():
            code = CodeKept.from_dict(selected["code"])
            lines += [
                f"## {label}, {selected['kept']} tests",
                "",
                f"Classes that lost every method the full suite reached: {len(code.lost_classes)}. "
                f"Methods no longer reached: {len(code.lost_methods)}.",
                "",
                "### Classes",
                "",
                *(f"* `{name}`" for name in code.lost_classes),
                "",
                "### Methods",
                "",
                *(f"* `{name}`" for name in code.lost_methods),
                "",
            ]
        return "\n".join(lines)

    def _by_budget(self) -> list[tuple[str, dict[str, Any], dict[str, list[dict[str, Any]]]]]:
        """Group each Selected suite with the comparison draws at its budget.

        Returns:
            Budget labels and versions in order of decreasing suite size.
        """
        versions = self._result["versions"]
        found = []
        for selected in sorted(
            (v for v in versions if v["version"] == "selected"),
            key=lambda v: (v["kept"], 0 if v["budget"] == "cover" else v["budget"]),
            reverse=True,
        ):
            budget = selected["budget"]
            label = "cover" if budget == "cover" else Budget(budget).label
            baselines: dict[str, list[dict[str, Any]]] = {}
            for version in versions:
                if version["budget"] == budget and version["version"] != "selected":
                    baselines.setdefault(version["version"], []).append(version)
            found.append((label, selected, baselines))
        return found

    @staticmethod
    def _baseline_label(name: str) -> str:
        """Keep custom names recognisable in the report.

        Returns:
            The display name of the baseline.
        """
        labels = {
            "random": "Random",
            "length-matched-random": "Length matched random",
            "greedy": "Greedy",
            "fast++": "FAST++",
            "tied": "Tied picks",
        }
        return labels.get(name, name)

    @classmethod
    def _row_name(cls, baseline: str, drawn: list[dict[str, Any]], selected: dict[str, Any]) -> str:
        """Name the row of a baseline. The tied picks also count their different draws and those equal to Selected.

        Returns:
            The name in the Version column.
        """
        label = cls._baseline_label(baseline)
        if baseline != TiedPicks.name:
            return label
        picks = [tuple(version["tests"]) for version in drawn]
        same = picks.count(tuple(selected["tests"]))
        equal = f", {same} equal to Selected" if same else ""
        return f"{label} ({len(set(picks))} different in {len(drawn)} draws{equal})"

    @staticmethod
    def _share_spread(values: list[float], selected: float) -> str:
        """Compare the unrounded shares so close draws keep their true rank.

        Returns:
            The mean, extremes and rank of Selected within this baseline.
        """
        rank = 1 + sum(value > selected for value in values)
        return f"{statistics.mean(values):.1%} ({min(values):.1%}, {max(values):.1%}), rank {rank}/{len(values) + 1}"

    @staticmethod
    def _spread(values: list[int]) -> str:
        return f"{statistics.mean(values):.1f} ({min(values)}, {max(values)})"
