"""Runs the Merge step on a recording and writes the merge folder that the benchmark reads."""

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.bench.versions import VersionPlan, VersionPlanner
from lesstests.coverage.code import RecordingCode
from lesstests.coverage.jacoco import JaCoCo
from lesstests.coverage.restcov import RestCov, SuiteCoverage
from lesstests.merge.merger import MergedTest, MergeOutcome, MergePlanner, Merger
from lesstests.privacy import write_private
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.record.test_recorder import Recorder
from lesstests.select.prerequisites import Prerequisites
from lesstests.select.selection import CoverOptions
from lesstests.subject.java import BuiltProject, JavaTest, Overlay, ProjectCopy
from lesstests.subject.subjects import Runners, Subject, SuiteCatalog

Progress = Callable[[int, int, RecordedTest], None]


class MergeRoundRunner:
    """Compiles the project with one round of merged copies and records each copy alone through the proxy."""

    def __init__(
        self,
        subject: Subject,
        meta: dict[str, Any],
        env: dict[str, str],
        progress: Progress | None,
        jacoco: JaCoCo | None = None,
    ) -> None:
        """Keep what every round needs to rebuild the project and reach the API. With `jacoco`, the agent runs too."""
        self._subject = subject
        self._meta = meta
        self._env = env
        self._progress = progress
        self._jacoco = jacoco

    def project(self, edited: dict[Path, str], folder: Path) -> BuiltProject:
        """Copy and compile the project with the edited test files on top of the subject's own overlays.

        Returns:
            The compiled copy.
        """
        source = Path(self._meta["project"])
        overlays = list(self._subject.overlays(source, self._meta["suite"]))
        for relative, text in sorted(edited.items()):
            path = folder / "sources" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            overlays.append(Overlay(path, str(Path("src", "test", "java") / relative)))
        built = self._subject.toolchain.project(source, folder / "project", tuple(overlays))
        built.prepare()
        return built

    def record(
        self,
        merged: list[MergedTest],
        edited: dict[Path, str],
        folder: Path,
        *,
        solo_folders: list[Path] | None = None,
    ) -> dict[JavaTest, RecordedTest]:
        """Record every merged test of one round alone.

        Returns:
            The record of each merged test.
        """
        print(f"Compiling round {folder.name} with {len(merged)} merged tests ...", flush=True)
        built = self.project(edited, folder)
        if solo_folders is None:
            return self._record(built, merged, folder)

        # Keep a private project, service lifetime, progress and dump directory for each retry.
        records: dict[JavaTest, RecordedTest] = {}
        for merge, solo in zip(merged, solo_folders, strict=True):
            workdir = solo / "project"
            ProjectCopy(built.workdir, workdir, (), ()).make()
            private = self._subject.toolchain.project(Path(self._meta["project"]), workdir, ())
            records |= self._record(private, [merge], solo)
        return records

    def _record(self, built: BuiltProject, merged: list[MergedTest], folder: Path) -> dict[JavaTest, RecordedTest]:
        # A later plan can give the same generated method name to a different request.
        root = built.workdir / "src" / "test" / "java"
        sources = {}
        for name in sorted({merge.test.class_name for merge in merged}):
            path = (root / Path(*name.split("."))).with_suffix(".java")
            sources[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        meta = {**self._meta, "merge_sources": sources}
        recording = Recording(folder / "recording")
        if not recording.has_meta and any(recording.tests_folder.glob("*.json")):
            raise ValueError(f"{folder} has recorded tests with unknown merge sources. Pick a new --out")
        connection = self._subject.connect(self._env, self._jacoco)
        runner = Runners.of(self._subject, built, folder / "testng", connection.settings)
        suite = self._subject.toolchain.suite(built, self._meta["package"], connection.settings)
        reset = self._subject.reset_policy
        code = connection.code
        recorder = Recorder(
            suite, runner, connection.service, connection.proxy, recording, reset, code, self._subject.redo_skipped
        )
        recorder.run(meta, self._progress, [merge.test for merge in merged])
        return {record.test: record for record in recording.records_for_coverage()}


class MergeFolder:
    """The folder `lesstests merge` writes and `lesstests bench` reads.

    It holds `meta.json`, `merges.json`, `plan.json`, `plan.md`, the compiled `project/` and the `merged/` recording.
    """

    def __init__(self, folder: Path) -> None:
        """Point at the folder, which may not exist yet."""
        self.folder = folder

    @property
    def project(self) -> Path:
        """The compiled copy every benchmark run starts from.

        Merge compiles its own copy with every kept merge. Without edits it can reuse the recording's
        copy, as `plan` does.
        """
        copy = self.meta().get("copy")
        return Path(copy) if copy else self.folder / "project"

    def meta(self) -> dict[str, Any]:
        """Read the facts of the recording the merge started from.

        Returns:
            The facts, plus the path of that recording.
        """
        return json.loads((self.folder / "meta.json").read_text(encoding="utf-8"))

    def plan(self) -> VersionPlan:
        """Read the versions the benchmark runs.

        Returns:
            The plan.
        """
        return VersionPlan.load(self.folder / "plan.json")

    def check_outside(self, recording: Recording) -> None:
        """Refuse a folder inside the recording, since its files would land among the recording's own.

        Raises:
            ValueError: If the folder sits inside the recording.
        """
        if self.folder.resolve().is_relative_to(recording.folder.resolve()):
            raise ValueError(f"--out {self.folder} sits inside the recording {recording.folder}. Pick another --out")

    def save_meta(self, meta: dict[str, Any]) -> None:
        """Write the facts."""
        self.folder.mkdir(parents=True, exist_ok=True)
        write_private(self.folder / "meta.json", json.dumps(meta, indent=2))

    def save(self, meta: dict[str, Any], outcome: MergeOutcome, skipped: list[tuple[JavaTest, str]]) -> None:
        """Write the facts and every merge tried, kept, or skipped with its reason."""
        self.save_meta(meta)
        merges = {
            "accepted": [merge.to_dict() for merge in outcome.accepted],
            "attempts": outcome.attempts,
            "skipped": [{"test": test.id, "reason": reason} for test, reason in skipped],
        }
        write_private(self.folder / "merges.json", json.dumps(merges, indent=1))

    def save_plan(self, plan: VersionPlan, note: str = "") -> None:
        """Write the plan as JSON for the benchmark and as Markdown for a reader, with an optional note below."""
        plan.save(self.folder / "plan.json")
        markdown = plan.markdown() + (f"\n{note}\n" if note else "")
        write_private(self.folder / "plan.md", markdown)


class MergeStudy:
    """The Merge step: merge the tests of a recording, check every merge live, and plan the versions to benchmark."""

    def __init__(
        self,
        recording: Recording,
        restcov: RestCov,
        coverage: SuiteCoverage,
        env: dict[str, str],
        rounds: int,
        progress: Progress | None = None,
        code: RecordingCode | None = None,
    ) -> None:
        """Keep the recording with its coverage, the credentials for the live rounds, and the round limit.

        With `code`, the rounds run the server with the JaCoCo agent and the plan counts server code.
        """
        self._recording = recording
        self._restcov = restcov
        self._coverage = coverage
        self._env = env
        self._rounds = rounds
        self._progress = progress
        self._code = code

    def run(self, out: Path) -> VersionPlan:
        """Merge, record the merged tests, compile the final project, measure the kept merges and plan.

        Returns:
            The plan with Original, Select and Select + Merge.

        Raises:
            ValueError: If Merge cannot rewrite the tests or the output holds a different merge.
        """
        folder = MergeFolder(out)
        folder.check_outside(self._recording)
        meta = self._recording.meta()
        # Merge runs its own tests without the limits requested for Record.
        meta.pop("memory_limits", None)
        subject = SuiteCatalog.recorded(meta)
        if not subject.toolchain.mergeable:
            suite = meta.get("suite")
            named = f"the {suite} suite of {subject.name}" if suite else subject.name
            raise ValueError(f"Merge only rewrites TestNG suites, not {named}. Use `lesstests plan`")
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        records = self._recording.records_for_coverage()
        MergePlanner.check_matching(records, api, self._coverage)
        jacoco = self._code.jacoco if self._code else None
        runner = MergeRoundRunner(subject, meta, self._env, self._progress, jacoco)
        planner = MergePlanner(records, api, self._recording.project_folder / "src" / "test" / "java")
        outcome = Merger(planner, runner, api, self._rounds).run(out / "rounds")
        merged = Recording(out / "merged")
        merged.check_resume(meta, list(outcome.records))
        facts = {**meta, "recording": str(self._recording.folder)}
        facts.pop("copy", None)
        if not outcome.accepted and self._has_build(records):
            facts["copy"] = str(self._recording.project_folder.resolve())
        folder.save(facts, outcome, planner.skipped)

        if "copy" not in facts:
            print(f"Compiling the final project with {len(outcome.accepted)} merged tests ...", flush=True)
            runner.project(planner.edited_files(outcome.accepted), out)
        merged_part = None
        if outcome.accepted:
            for record in outcome.records.values():
                merged.save(record)
                if self._code:
                    self._copy_dump(out / "rounds", merged, record.test)
            merged.write_meta(meta)
            merged_records = merged.records_for_coverage()
            merged_part = (SuiteCoverage.measure(merged, self._restcov, merged.folder / "coverage"), merged_records)
        plan = VersionPlanner(api, (self._coverage, records)).plan_with_merge(merged_part)
        if self._code:
            code = self._code.with_merged(Recording(out / "merged")) if outcome.accepted else self._code
            code.annotate(plan)
        folder.save_plan(plan)
        return plan

    def _has_build(self, records: list[RecordedTest]) -> bool:
        """Check the Maven copy needed by Bench, including each recorded test class.

        Returns:
            Whether the recording still has its compiled tests and local dependencies.
        """
        project = self._recording.project_folder
        classes = project / "target" / "test-classes"
        try:
            dependencies = (project / "classpath.txt").read_text(encoding="utf-8").strip().split(os.pathsep)
            if not all(
                path.is_absolute() and path.is_file() and path.stat().st_size for path in map(Path, dependencies)
            ):
                return False
            names = {record.test.class_name for record in records}
            for name in names:
                path = (classes / Path(*name.split("."))).with_suffix(".class")
                with path.open("rb") as stream:
                    if stream.read(4) != b"\xca\xfe\xba\xbe":
                        return False
            return classes.is_dir()
        except (OSError, ValueError):
            return False

    @staticmethod
    def _copy_dump(rounds: Path, merged: Recording, test: JavaTest) -> None:
        """Copy the dump of a kept merge from the round that recorded it. Merged tests have ids no round shares.

        Raises:
            FileNotFoundError: If no round, or more than one, holds it.
        """
        found = sorted(rounds.glob(f"*/recording/code-coverage/exec/{test.id}.exec"))
        if len(found) != 1:
            raise FileNotFoundError(f"Expected one code coverage dump for {test.id} in {rounds}, found {len(found)}")
        target = merged.exec_of(test)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(found[0], target)


class PlanStudy:
    """Plans Original and Select from a recording without Merge, for a suite Merge can't rewrite, like Fineract."""

    def __init__(self, recording: Recording, coverage: SuiteCoverage, code: RecordingCode | None = None) -> None:
        """Keep the recording with its coverage, and its server code coverage when it has some."""
        self._recording = recording
        self._coverage = coverage
        self._code = code

    def run(self, out: Path, options: CoverOptions | None = None, prerequisites: Prerequisites | None = None) -> str:
        """Write the folder the benchmark reads. It names the recording's copy, so nothing gets built again.

        Returns:
            What the recordings predict, as Markdown.
        """
        folder = MergeFolder(out)
        folder.check_outside(self._recording)
        meta = self._recording.meta()
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        records = self._recording.records_for_coverage()
        plan = VersionPlanner(api, (self._coverage, records), self._recording.failures()).plan(
            options, prerequisites=prerequisites
        )
        if self._code is not None:
            self._code.annotate(plan)
        recording = str(self._recording.folder)
        facts = {**meta, "recording": recording, "copy": str(self._recording.project_folder)}
        self._check_previous(folder, plan, facts)
        folder.save_meta(facts)
        single = sum(record.requests == 1 for record in records)
        note = f"{single} of {len(records)} tests sent exactly one request."
        folder.save_plan(plan, note)
        return (folder.folder / "plan.md").read_text(encoding="utf-8")

    @staticmethod
    def _check_previous(folder: MergeFolder, plan: VersionPlan, facts: dict[str, Any]) -> None:
        """Protect real merge and benchmark results before replacing the plan.

        Raises:
            ValueError: If the folder has a merge or measurements of a different plan.
        """
        out = folder.folder
        if any((out / name).exists() for name in ("merges.json", "merged", "rounds")):
            raise ValueError(f"{out} holds merge results. Pick another --out folder.")
        bench = out / "bench"
        if not bench.is_dir() or not any(bench.iterdir()):
            return
        schedule = {version.name: [test.id for test in version.tests] for version in plan.versions}
        saved = bench / "runs" / "plan.json"
        try:
            previous = folder.plan()
            if (
                json.loads(saved.read_text(encoding="utf-8")) == schedule
                and folder.meta() == facts
                and previous.versions == plan.versions
                and previous.settings() == plan.settings()
            ):
                return
        except (OSError, KeyError, TypeError, ValueError):
            pass
        raise ValueError(f"{out} holds benchmark results for another or unknown plan. Pick another --out folder.")
