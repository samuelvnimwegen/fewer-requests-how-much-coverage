import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from fake_boundary import ADD_PET, GET_ORDER, FakeSession, make_recording
from fake_restcov import FakeRestCov

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.bench import benchmark
from lesstests.boundary.runs import BoundarySession
from lesstests.coverage import code, jacoco
from lesstests.coverage import restcov as restcov_module
from lesstests.coverage.restcov import Criterion, SuiteCoverage
from lesstests.coverage.values import ParameterValues
from lesstests.merge import merge_and_plan as merge_study
from lesstests.record import test_recorder as recording_module
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.rerun import run as rerun_module
from lesstests.rerun.order import RunOrder
from lesstests.subject import subjects
from lesstests.subject.java import JavaTest, JUnitLauncher, JUnitSuite, MavenProject, Outcome
from lesstests.subject.subjects import PETSTORE


def _recording(folder: Path) -> Recording:
    recording = Recording(folder)
    for name in ("a", "b", "c", "d"):
        request = HttpRequest("GET", f"/v2/{name}", Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, [exchange]))
    recording.write_meta({"spec": str(folder / "spec.json")})
    return recording


@pytest.fixture
def restcov(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeRestCov, list[tuple[Path, Path]]]:
    fake = FakeRestCov()
    made: list[tuple[Path, Path]] = []

    def build(script: Path, spec: Path, base_path: str | None = None) -> FakeRestCov:
        made.append((script, spec))
        return fake

    monkeypatch.setattr(restcov_module, "RestCov", build)
    return fake, made


def test_select_measures_the_suite_once_then_reuses_the_saved_coverage(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: A second study reuses current coverage."""
    fake, _ = restcov
    recording = _recording(tmp_path / "rec")
    args = ["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--budgets", "50"]
    args += ["--draws", "2"]

    # A cache miss measures 4 single tests and the whole suite, then Selected, 2 draws of each baseline and the
    # regression suite. The fake has no operations, so the smoke suite is empty and is not measured.
    cli.main(args)
    assert len(fake.measured) == 11
    assert (recording.folder / "coverage" / "coverage.json").exists()
    result = json.loads((recording.folder / "selection" / "selection.json").read_text())
    assert {version["budget"] for version in result["versions"]} == {0.5}
    assert {version["kept"] for version in result["versions"]} == {2}

    # A cache hit only measures the 6 smaller versions again.
    fake.measured.clear()
    cli.main(args)
    assert all(recording.folder / "selection" in logs.parents for logs in fake.measured)
    assert len(fake.measured) == 6


def test_select_measures_again_when_the_recording_changed(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: Changing a recording replaces its saved coverage."""
    fake, _ = restcov
    recording = _recording(tmp_path / "rec")
    args = ["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--budgets", "50"]
    args += ["--draws", "2"]
    cli.main(args)
    saved = recording.folder / "coverage" / "coverage.json"

    # A new test: 5 single tests, the whole suite and 6 versions.
    exchange = Exchange(HttpRequest("GET", "/v2/e", Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
    recording.save(RecordedTest(JavaTest("suite.Api", "e"), Outcome.PASSED, 1.0, [exchange]))
    fake.measured.clear()
    cli.main(args)
    assert len(fake.measured) == 12
    assert json.loads((recording.folder / "selection" / "selection.json").read_text())["tests"] == 5

    # The same test recorded again. The saved file is pushed back in time, so the order doesn't hang on the clock.
    recording.save(RecordedTest(JavaTest("suite.Api", "a"), Outcome.PASSED, 1.0, [exchange]))
    os.utime(saved, (0, 0))
    fake.measured.clear()
    cli.main(args)
    assert len(fake.measured) == 12
    assert json.loads(saved.read_text())["tests"]["suite.Api.a"] == [["path", "GET /v2/e HTTP/1.1"]]


def test_coverage_takes_restcov_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    _, made = restcov
    recording = _recording(tmp_path / "rec")
    monkeypatch.setenv("LESSTESTS_RESTCOV", str(tmp_path / "from-env" / "restcov.py"))
    cli.main(["coverage", "--recording", str(recording.folder)])
    assert made == [((tmp_path / "from-env" / "restcov.py").resolve(), tmp_path / "rec" / "spec.json")]
    assert (recording.folder / "coverage" / "coverage.json").exists()


def test_coverage_without_restcov_stops_with_a_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LESSTESTS_RESTCOV", raising=False)
    recording = _recording(tmp_path / "rec")
    with pytest.raises(SystemExit, match="LESSTESTS_RESTCOV"):
        cli.main(["coverage", "--recording", str(recording.folder)])


class FakeMaven:
    support_overlay = staticmethod(MavenProject.support_overlay)

    def __init__(self, source: Path, workdir: Path, overlays: tuple[Any, ...] = ()) -> None:
        self.source = source
        self.workdir = workdir
        self.overlays = overlays

    def prepare(self) -> None:
        pass


class FakeRecorder:
    made: list["FakeRecorder"] = []
    skip: tuple[JavaTest, ...] = ()

    def __init__(
        self,
        suite: Any,
        runner: Any,
        service: Any,
        proxy: Any,
        recording: Recording,
        reset: Any = None,
        code: Any = None,
        redo_skipped: int = 0,
        verify: Any = None,
    ) -> None:
        self.suite = suite
        self.service = service
        self.recording = recording
        self.reset = reset
        self.code = code
        self.redo_skipped = redo_skipped
        self.meta: dict[str, Any] = {}
        self.tests: list[Any] | None = None
        FakeRecorder.made.append(self)

    def run(self, meta: dict[str, Any], progress: Any = None, tests: list[Any] | None = None) -> None:
        self.meta = meta
        self.tests = tests
        for test in FakeRecorder.skip:
            self.recording.save(RecordedTest(test, Outcome.SKIPPED, 1.0))


def test_record_wires_the_subject_and_suite_into_the_recorder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    FakeRecorder.made.clear()
    out = tmp_path / "rec"
    cli.main(["record", "--project", str(tmp_path / "petstore"), "--suite", "multi-agent", "--out", str(out)])

    recorder = FakeRecorder.made[0]
    assert recorder.suite.package == "generations.multi_agent_chain"
    assert recorder.suite.project == out.resolve() / "project"
    assert recorder.recording.folder == out.resolve()
    assert recorder.service.address.port == 8082
    assert recorder.meta["suite"] == "multi-agent"
    assert recorder.meta["spec"] == str((tmp_path / "petstore").resolve() / "specification-petstore.json")


@pytest.mark.parametrize(("name", "redo"), [("vampi", 3), ("restful-booker", 0)])
def test_record_wires_vampi_and_restful_booker_like_petstore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, redo: int
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    FakeRecorder.made.clear()
    project = tmp_path / name
    args = ["record", "--subject", name, "--project", str(project), "--suite", "single-agent"]
    cli.main([*args, "--out", str(tmp_path / "rec")])

    recorder = FakeRecorder.made[0]
    subject = subjects.SUBJECTS[name]
    assert isinstance(subject, subjects.LocalSubject)
    assert recorder.suite.package == "generations"
    assert recorder.service.address.port == subject.service_port
    assert recorder.redo_skipped == redo
    assert recorder.meta["subject"] == name
    assert recorder.meta["spec"] == str(project.resolve() / "specification.json")
    assert recorder.meta["image"].split("@")[1].startswith("sha256:")


def test_record_names_the_tests_that_are_still_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    monkeypatch.setattr(FakeRecorder, "skip", (JavaTest("generations.Me", "b"), JavaTest("generations.Home", "a")))
    args = ["record", "--subject", "vampi", "--project", str(tmp_path / "vampi"), "--suite", "multi-agent"]
    cli.main([*args, "--out", str(tmp_path / "rec")])
    assert "2 tests are still skipped:\n  generations.Home.a\n  generations.Me.b\n" in capsys.readouterr().out


def test_env_file_skips_comments_and_strips_quotes(tmp_path: Path) -> None:
    path = tmp_path / "drive.env"
    path.write_text('# Drive\nGOOGLE_CLIENT_ID="abc"\n\nGOOGLE_REFRESH_TOKEN = x=y\nbroken line\n')
    assert cli.EnvFile.read(path) == {"GOOGLE_CLIENT_ID": "abc", "GOOGLE_REFRESH_TOKEN": "x=y"}
    assert cli.EnvFile.read(None) == {}


def test_env_file_reads_a_byte_order_mark_and_export_lines(tmp_path: Path) -> None:
    path = tmp_path / "drive.env"
    path.write_bytes(b"\xef\xbb\xbfGOOGLE_CLIENT_ID=abc\r\nexport GOOGLE_CLIENT_SECRET=def\r\n")
    assert cli.EnvFile.read(path) == {"GOOGLE_CLIENT_ID": "abc", "GOOGLE_CLIENT_SECRET": "def"}


def test_record_on_google_drive_stops_without_the_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    args = ["record", "--subject", "google-drive", "--project", str(tmp_path / "drive"), "--suite", "single-agent"]
    with pytest.raises(ValueError, match="GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN"):
        cli.main([*args, "--out", str(tmp_path / "rec")])


class TrackedMaven(FakeMaven):
    made: list["TrackedMaven"] = []

    def __init__(self, source: Path, workdir: Path, overlays: tuple[Any, ...] = ()) -> None:
        super().__init__(source, workdir, overlays)
        TrackedMaven.made.append(self)


def _merge_ready_recording(tmp_path: Path) -> Recording:
    recording = _recording(tmp_path / "rec")
    (tmp_path / "spec.json").write_text(json.dumps({"openapi": "3.0.0", "paths": {}}))
    meta = {"subject": "petstore", "suite": "single-agent", "package": "generations.single_agent"}
    recording.write_meta({**meta, "project": str(tmp_path / "petstore"), "spec": str(tmp_path / "spec.json")})
    return recording


def test_merge_without_merges_still_compiles_the_project_and_plans_three_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", TrackedMaven)
    TrackedMaven.made.clear()
    recording = _merge_ready_recording(tmp_path)
    out = tmp_path / "merge"
    cli.main(["merge", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(out)])

    merges = json.loads((out / "merges.json").read_text())
    assert (merges["accepted"], merges["attempts"]) == ([], [])

    # The description documents no operation, so every one-request test is listed with that reason.
    assert {entry["reason"] for entry in merges["skipped"]} == {"its request matched no documented operation"}
    assert len(merges["skipped"]) == 4
    assert json.loads((out / "meta.json").read_text())["recording"] == str(recording.folder.resolve())
    assert [maven.workdir for maven in TrackedMaven.made] == [out.resolve() / "project"]
    versions = json.loads((out / "plan.json").read_text())["versions"]
    assert [(version["name"], len(version["tests"])) for version in versions] == [
        ("Original", 4),
        ("Select", 4),
        ("Select + Merge", 4),
    ]


class FakeBenchmark:
    made: list["FakeBenchmark"] = []

    def __init__(
        self, plan: Any, runner: Any, proxy: Any, log: Any, service: Any, measure: Any, code: Any = None
    ) -> None:
        self.plan = plan
        self.runner = runner
        self.service = service
        self.code = code
        self.args: tuple[Any, ...] = ()
        FakeBenchmark.made.append(self)

    def run(self, out: Path, rounds: int, warmup: int = 1, progress: Any = None) -> list[Any]:
        self.args = (out, rounds, warmup)
        out.mkdir(parents=True, exist_ok=True)
        return []

    @staticmethod
    def repeated(out: Path, rounds: int) -> int:
        assert rounds >= 1
        return 0

    @staticmethod
    def dumps(out: Path, runs: list[Any]) -> dict[Any, Path]:
        return {}


class FakeBenchReport:
    def __init__(self, plan: Any, runs: list[Any], repeated: int = 0, code: Any = None) -> None:
        pass

    def markdown(self) -> str:
        return "report\n"


@dataclass
class FakeRunner:
    project: Any
    output: Path
    timeout: float = 300.0
    settings: Any = None
    launcher: Any = None
    suite_timeout: float = 1800.0


def test_bench_runs_the_merge_projects_copy_with_the_recordings_base_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "merge"
    folder.mkdir()
    (tmp_path / "spec.json").write_text(json.dumps({"openapi": "3.0.0", "paths": {}}))
    meta = {"subject": "petstore", "spec": str(tmp_path / "spec.json"), "restcov_base_path": "/v2"}
    (folder / "meta.json").write_text(json.dumps({**meta, "project": str(tmp_path / "petstore")}))
    (folder / "plan.json").write_text(json.dumps({"versions": []}))
    base_paths: list[str | None] = []

    def build(script: Path, spec: Path, base_path: str | None = None) -> FakeRestCov:
        base_paths.append(base_path)
        return FakeRestCov()

    monkeypatch.setattr(restcov_module, "RestCov", build)
    monkeypatch.setattr(subjects, "JvmRunner", FakeRunner)
    monkeypatch.setattr(benchmark, "Benchmark", FakeBenchmark)
    monkeypatch.setattr(benchmark, "BenchReport", FakeBenchReport)
    FakeBenchmark.made.clear()
    cli.main(["bench", "--merge", str(folder), "--rounds", "3", "--restcov", "restcov.py"])

    bench = FakeBenchmark.made[0]
    assert base_paths == ["/v2"]
    assert bench.runner.project.workdir == folder.resolve() / "project"
    assert bench.runner.output == folder.resolve() / "bench"
    assert bench.args == (folder.resolve() / "bench", 3, 1)
    assert (folder / "bench" / "report.md").read_text() == "report\n"


def test_bench_runs_an_evomaster_plan_with_junit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: bench takes the toolchain of the suite the plan was made from."""
    folder = tmp_path / "plan"
    folder.mkdir()
    (tmp_path / "spec.json").write_text(json.dumps({"openapi": "3.0.0", "paths": {}}))
    meta = {"subject": "vampi", "suite": "evomaster", "spec": str(tmp_path / "spec.json")}
    (folder / "meta.json").write_text(json.dumps({**meta, "project": str(tmp_path / "vampi-evomaster")}))
    (folder / "plan.json").write_text(json.dumps({"versions": []}))
    monkeypatch.setattr(restcov_module, "RestCov", lambda *args, **kwargs: FakeRestCov())
    monkeypatch.setattr(subjects, "JvmRunner", FakeRunner)
    monkeypatch.setattr(benchmark, "Benchmark", FakeBenchmark)
    monkeypatch.setattr(benchmark, "BenchReport", FakeBenchReport)
    FakeBenchmark.made.clear()
    cli.main(["bench", "--plan", str(folder), "--rounds", "1", "--restcov", "restcov.py"])

    runner = FakeBenchmark.made[0].runner
    assert isinstance(runner.launcher, JUnitLauncher)
    assert isinstance(runner.project, MavenProject)
    assert runner.project.helpers == JUnitLauncher.HELPERS


def test_merge_stops_when_its_matching_differs_from_restcov(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", TrackedMaven)
    recording = _merge_ready_recording(tmp_path)

    # The tool matches GET /v2/a to an operation, but the fake RESTCov only ever reports path items.
    (tmp_path / "spec.json").write_text(json.dumps({"openapi": "3.0.0", "paths": {"/v2/a": {"get": {}}}}))
    args = ["merge", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(tmp_path / "m")]
    with pytest.raises(ValueError, match="match 1 tests to other operations, such as suite.Api.a"):
        cli.main(args)


def test_merge_refuses_an_out_folder_inside_the_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", TrackedMaven)
    recording = _merge_ready_recording(tmp_path)
    args = ["merge", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(recording.folder)]
    with pytest.raises(ValueError, match="sits inside the recording"):
        cli.main(args)


def test_bench_needs_at_least_one_round(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["bench", "--merge", str(tmp_path), "--rounds", "0"])
    assert "needs at least 1" in capsys.readouterr().err


class FakeMavenWithHelpers(FakeMaven):
    def __init__(
        self, source: Path, workdir: Path, overlays: tuple[Any, ...] = (), helpers: tuple[Path, ...] = ()
    ) -> None:
        super().__init__(source, workdir, overlays)
        self.helpers = helpers


def test_record_takes_the_toolchain_of_the_evomaster_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMavenWithHelpers)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    FakeRecorder.made.clear()
    project = tmp_path / "petstore-evomaster"
    args = ["record", "--subject", "petstore", "--project", str(project), "--suite", "evomaster"]
    cli.main([*args, "--out", str(tmp_path / "rec")])

    recorder = FakeRecorder.made[0]
    assert isinstance(recorder.suite, JUnitSuite)
    assert recorder.suite.package == "evomaster.petstore"
    assert cast(Any, recorder.suite.project).helpers == JUnitLauncher.HELPERS
    assert recorder.service.address.port == PETSTORE.service_port
    assert recorder.meta["suite"] == "evomaster"
    assert recorder.meta["spec"] == str(project.resolve() / "specification-petstore.json")


class FakeGradle(FakeMaven):
    def __init__(
        self,
        source: Path,
        workdir: Path,
        module: str,
        overlays: tuple[Any, ...] = (),
        env: Any = None,
        helpers: tuple[Path, ...] = (),
    ) -> None:
        super().__init__(source, workdir, overlays)
        self.module = module
        self.helpers = helpers


class FakeJUnitSuite:
    def __init__(self, project: Any, package: str, settings: Any = None) -> None:
        self.project = project
        self.package = package
        self.settings = settings

    def tests(self) -> list[JavaTest]:
        prefix = "org.apache.fineract.integrationtests"
        return [JavaTest(f"{prefix}.GroupTest", "a"), JavaTest(f"{prefix}.LoanTest", "b")]


def test_record_on_fineract_uses_gradle_junit_and_a_per_class_reset_and_only_records_the_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: Fineract records selected JUnit methods with its compiled listeners and class reset."""
    monkeypatch.setattr(subjects, "GradleProject", FakeGradle)
    monkeypatch.setattr(subjects, "JUnitSuite", FakeJUnitSuite)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    FakeRecorder.made.clear()
    out = tmp_path / "rec"
    args = ["record", "--subject", "fineract", "--project", str(tmp_path / "fineract"), "--suite", "integration-tests"]
    cli.main([*args, "--out", str(out), "--only", r"\.GroupTest\."])

    recorder = FakeRecorder.made[0]
    assert recorder.suite.project.module == ":integration-tests"
    assert [helper.name for helper in recorder.suite.project.helpers] == ["LesstestsJUnit.java", "FaultEvidence.java"]
    assert recorder.suite.settings.public_env["BACKEND_PORT"] == "8091"

    # The address is no secret, so the console logs keep it.
    assert recorder.suite.settings.hide_secrets("127.0.0.1:8091") == "127.0.0.1:8091"
    assert recorder.service.address.port == 8092
    assert recorder.reset.facts() == {"reset": "every class"}
    assert recorder.tests is not None
    assert [test.method for test in recorder.tests] == ["a"]
    assert recorder.meta["only"] == r"\.GroupTest\."
    assert recorder.meta["database_image"] == "postgres:18.3"

    # The build makes the description, so it sits in the copy and not in the source.
    assert recorder.meta["spec"] == str(out.resolve() / "project" / subjects.FINERACT.spec_file)


def test_merge_refuses_a_suite_it_cannot_rewrite(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _recording(tmp_path / "rec")
    recording.write_meta({"subject": "fineract", "spec": str(tmp_path / "spec.json")})
    args = ["merge", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(tmp_path / "m")]
    with pytest.raises(ValueError, match="not fineract. Use `lesstests plan`"):
        cli.main(args)
    assert not (tmp_path / "m").exists()


def test_plan_refuses_an_out_folder_inside_the_recording(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _merge_ready_recording(tmp_path)
    before = (recording.folder / "meta.json").read_text()
    args = ["plan", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(recording.folder)]
    with pytest.raises(ValueError, match="sits inside the recording"):
        cli.main(args)
    assert (recording.folder / "meta.json").read_text() == before


def test_plan_writes_original_and_select_and_points_bench_at_the_recordings_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _merge_ready_recording(tmp_path)
    out = tmp_path / "plan"
    cli.main(["plan", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(out)])

    versions = json.loads((out / "plan.json").read_text())["versions"]
    assert [version["name"] for version in versions] == ["Original", "Select"]
    assert "4 of 4 tests sent exactly one request." in (out / "plan.md").read_text()
    meta = json.loads((out / "meta.json").read_text())
    assert meta["copy"] == str(recording.folder.resolve() / "project")

    monkeypatch.setattr(subjects, "JvmRunner", FakeRunner)
    monkeypatch.setattr(benchmark, "Benchmark", FakeBenchmark)
    monkeypatch.setattr(benchmark, "BenchReport", FakeBenchReport)
    FakeBenchmark.made.clear()
    cli.main(["bench", "--plan", str(out), "--rounds", "3", "--restcov", "restcov.py"])
    assert FakeBenchmark.made[0].runner.project.workdir == recording.folder.resolve() / "project"


def _jacoco_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "jacoco"
    folder.mkdir()
    (folder / "jacocoagent.jar").write_text("")
    (folder / "jacococli.jar").write_text("")
    return folder


def test_record_with_code_coverage_runs_the_agent_copies_the_classes_and_says_so_in_the_facts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    copied: list[Path] = []
    monkeypatch.setattr(jacoco.AgentCoverage, "classes", lambda self, target: copied.append(target))
    FakeRecorder.made.clear()
    out = tmp_path / "rec"
    args = ["record", "--project", str(tmp_path / "petstore"), "--suite", "multi-agent", "--out", str(out)]
    cli.main([*args, "--code-coverage", "--jacoco", str(_jacoco_folder(tmp_path))])

    recorder = FakeRecorder.made[0]
    assert recorder.code.facts() == {"code_coverage": True}
    assert copied == [out.resolve() / "code-coverage" / "classes"]


def test_record_without_the_flag_keeps_the_facts_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(recording_module, "Recorder", FakeRecorder)
    FakeRecorder.made.clear()
    cli.main(["record", "--project", str(tmp_path / "p"), "--suite", "multi-agent", "--out", str(tmp_path / "rec")])
    assert "code_coverage" not in FakeRecorder.made[0].meta
    assert not FakeRecorder.made[0].code.on


def test_record_with_code_coverage_on_a_live_api_stops_with_a_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ["record", "--subject", "google-drive", "--project", str(tmp_path), "--suite", "multi-agent"]
    with pytest.raises(SystemExit, match="google-drive has no JVM server"):
        cli.main([*args, "--out", str(tmp_path / "rec"), "--code-coverage", "--jacoco", str(_jacoco_folder(tmp_path))])


def test_record_with_code_coverage_needs_jacoco(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LESSTESTS_JACOCO", raising=False)
    args = ["record", "--project", str(tmp_path), "--suite", "multi-agent", "--out", str(tmp_path / "rec")]
    with pytest.raises(SystemExit, match="LESSTESTS_JACOCO"):
        cli.main([*args, "--code-coverage"])


class FakeRecordingCode:
    jacoco = jacoco.JaCoCo(Path("/j"))


@pytest.mark.parametrize("flag", [True, False])
def test_bench_runs_the_agent_for_a_recording_with_code_coverage_unless_told_not_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: bool
) -> None:
    folder = tmp_path / "plan"
    folder.mkdir()
    (tmp_path / "spec.json").write_text(json.dumps({"openapi": "3.0.0", "paths": {}}))
    meta = {"subject": "petstore", "spec": str(tmp_path / "spec.json"), "code_coverage": True}
    (folder / "meta.json").write_text(json.dumps({**meta, "project": str(tmp_path), "recording": str(tmp_path / "r")}))
    (folder / "plan.json").write_text(json.dumps({"versions": []}))
    monkeypatch.setattr(restcov_module, "RestCov", lambda *args, **kwargs: FakeRestCov())
    monkeypatch.setattr(subjects, "JvmRunner", FakeRunner)
    monkeypatch.setattr(benchmark, "Benchmark", FakeBenchmark)
    monkeypatch.setattr(benchmark, "BenchReport", FakeBenchReport)
    monkeypatch.setattr(
        cli.JaCoCoOption, "recording_code", classmethod(lambda cls, args, recording: FakeRecordingCode())
    )
    monkeypatch.setattr(
        code.BenchCode, "count", classmethod(lambda cls, _code, dumps, original: code.BenchCode({}, {}))
    )
    FakeBenchmark.made.clear()
    args = ["bench", "--plan", str(folder), "--rounds", "1", "--restcov", "r.py"]
    cli.main([*args, "--no-code-coverage"] if flag else args)
    assert FakeBenchmark.made[0].code.on is not flag


def test_every_command_on_a_recording_with_code_coverage_checks_the_helper_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"subject": "petstore", "code_coverage": True})
    checked: list[bool] = []
    monkeypatch.setattr(code.RecordingCode, "__init__", lambda self, recordings, jacoco, code: None)
    monkeypatch.setattr(code.RecordingCode, "check", lambda self: checked.append(True))
    args = cli.argparse.Namespace(jacoco=_jacoco_folder(tmp_path))
    assert cli.JaCoCoOption.recording_code(args, recording) is not None
    assert checked == [True]


def test_cover_commands_agree_on_the_minimum_and_report_each_enabled_family(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: Select and plan report the same cover and count the traffic it keeps."""
    (tmp_path / "spec.json").write_text(json.dumps({"paths": {"/orders": {"post": {}}}}))
    recording = Recording(tmp_path / "cover")
    recording.write_meta({"spec": str(tmp_path / "spec.json")})
    for name, values in [("cheap", [True]), ("both", [True, False]), ("costly", [False, True, True])]:
        exchanges = [
            Exchange(
                HttpRequest("POST", "/orders?command=open", Headers(), Body(json.dumps({"ok": v}).encode())),
                HttpResponse(200, "OK", Headers(), Body()),
            )
            for v in values
        ]
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1, exchanges))
    common = [
        "--recording",
        str(recording.folder),
        "--restcov",
        "fake",
        "--objective",
        "tests",
        "--traffic",
        "commands,modes,fields,readbacks",
    ]
    out = tmp_path / "plan"
    cli.main(["plan", *common, "--out", str(out)])
    cli.main(["select", *common])
    selected = json.loads((recording.folder / "selection" / "selection.json").read_text())["groups"]["Select"]
    planned = json.loads((out / "plan.json").read_text())["versions"][1]
    assert selected["tests"] == planned["tests"] == ["suite.Api.both"]
    assert selected["requests"] == planned["requests"] == 2
    assert selected["traffic"] == planned["traffic"] == {"commands": 1, "modes": 2, "fields": 1, "readbacks": 0}
    for report in [out / "plan.md", recording.folder / "selection" / "report.md"]:
        assert "| modes | 2 | 2 |" in report.read_text()
        assert "| readbacks | 0 | 0 |" in report.read_text()


@pytest.mark.parametrize("options", [["--traffic", "other"], ["--traffic-share", "nan"], ["--traffic-share", "1.01"]])
def test_invalid_traffic_options_fail_before_reading_the_recording(options: list[str]) -> None:
    """Requirement: Both commands reject invalid families and shares before measuring coverage."""
    for command in [["select"], ["plan", "--out", "unused"]]:
        with pytest.raises(SystemExit, match="Unknown traffic families|Traffic share must be"):
            cli.main([*command, "--recording", "missing", *options])


def test_cover_and_percentage_use_the_same_passing_pool(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: Cover keeps the fewest eligible tests for all reachable items alongside percentage budgets."""
    recording = _recording(tmp_path / "rec")
    first = recording.records()[0]
    recording.save(RecordedTest(JavaTest("suite.Api", "duplicate"), Outcome.PASSED, 1.0, first.exchanges))
    failed = Exchange(HttpRequest("GET", "/failed", Headers(), Body()), HttpResponse(500, "", Headers(), Body()))
    recording.save(RecordedTest(JavaTest("suite.Api", "failed"), Outcome.FAILED, 1.0, [failed]))
    cli.main(
        [
            "select",
            "--recording",
            str(recording.folder),
            "--restcov",
            "restcov.py",
            "--passing-only",
            "--budgets",
            "cover",
            "50",
            "--draws",
            "2",
        ]
    )
    versions = json.loads((recording.folder / "selection" / "selection.json").read_text())["versions"]
    assert [(v["budget"], v["kept"], v["lost"]["all"]) for v in versions if v["version"] == "selected"] == [
        ("cover", 4, 1),
        (0.5, 3, 2),
    ]
    assert all(v["kept"] == (4 if v["budget"] == "cover" else 3) for v in versions)


def test_select_keeps_its_two_random_baselines_by_default_and_takes_others_by_name(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: A plain `select` compares with the two random baselines. Greedy and FAST++ come by name."""
    recording = _recording(tmp_path / "rec")
    common = ["select", "--recording", str(recording.folder), "--restcov", "restcov.py"]
    saved = recording.folder / "selection" / "selection.json"

    cli.main([*common, "--budgets", "50", "--draws", "2"])
    result = json.loads(saved.read_text())
    assert [(v["version"], v["draw"]) for v in result["versions"]] == [
        ("selected", 0),
        ("random", 1),
        ("length-matched-random", 1),
        ("random", 2),
        ("length-matched-random", 2),
    ]
    assert "fast_text" not in result
    assert [(suite["suite"], suite["version"]) for suite in result["named"]] == [
        ("regression", "selected"),
        ("smoke", "selected"),
    ]
    report = saved.with_name("report.md").read_text()
    assert "Greedy" not in report and "FAST++" not in report

    cli.main([*common, "--budgets", "50", "--draws", "2", "--baselines", "random", "greedy", "fast++"])
    result = json.loads(saved.read_text())
    assert [(v["version"], v["draw"]) for v in result["versions"]] == [
        ("selected", 0),
        ("random", 1),
        ("greedy", 1),
        ("fast++", 1),
        ("random", 2),
        ("fast++", 2),
    ]

    # The fake recording has no project copy, so FAST++ reads the recorded requests.
    assert result["fast_text"] == "recorded requests"
    assert [suite["version"] for suite in result["named"]] == ["selected", "greedy", "selected", "greedy"]

    cli.main([*common, "--budgets", "50", "--draws", "2", "--baselines", "greedy", "random"])
    result = json.loads(saved.read_text())
    assert [v["version"] for v in result["versions"]] == ["selected", "greedy", "random", "random"]
    assert "fast_text" not in result
    report = saved.with_name("report.md").read_text()
    assert "| Greedy |" in report and "FAST++" not in report and "## Regression and smoke suites" in report

    with pytest.raises(SystemExit, match="apply only to the fixed budget study"):
        cli.main([*common, "--objective", "tests", "--baselines", "greedy"])
    with pytest.raises(SystemExit):
        cli.main([*common, "--baselines", "fast-r"])


def test_select_draws_the_tied_picks_by_name(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: `--baselines tied` adds picks with the tests, items and requests of Selected."""
    recording = _recording(tmp_path / "rec")
    common = ["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--budgets", "50"]
    cli.main([*common, "--draws", "3", "--baselines", "tied"])
    versions = json.loads((recording.folder / "selection" / "selection.json").read_text())["versions"]
    assert [(v["version"], v["draw"]) for v in versions] == [("selected", 0), ("tied", 1), ("tied", 2), ("tied", 3)]
    assert len({(v["kept"], v["covered"]["all"], v["requests"]) for v in versions}) == 1
    assert "| Tied picks (" in (recording.folder / "selection" / "report.md").read_text()

    with pytest.raises(SystemExit, match="The tied picks hold the program of fewest-requests only"):
        cli.main([*common, "--baselines", "tied", "--filling-rule", "cover-twice"])


@pytest.mark.parametrize(
    "budgets",
    [
        [],
        ["--budgets", "75", "50", "25"],
        ["--budgets", "cover", "75", "50", "25"],
        ["--budgets", "cover", "75%", "50", "25%"],
    ],
)
def test_percentage_budgets_keep_their_selected_and_random_tests(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], budgets: list[str]
) -> None:
    """Requirement: Percentage budgets keep the same Selected and random test IDs when cover is added."""
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"spec": str(tmp_path / "spec.json")})
    for name, paths in (("d", 1), ("c", 2), ("b", 3), ("a", 4)):
        exchanges = [
            Exchange(HttpRequest("GET", f"/{name}/{i}", Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
            for i in range(paths)
        ]
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, exchanges))
    cli.main(["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--draws", "2", *budgets])
    versions = json.loads((recording.folder / "selection" / "selection.json").read_text())["versions"]
    rows = [
        (v["budget"], v["version"], v["draw"], v["tests"])
        for v in versions
        if v["budget"] != "cover" and v["version"] in ("selected", "random")
    ]
    expected = [
        (0.75, "selected", 0, "abc"),
        (0.75, "random", 1, "bcd"),
        (0.75, "random", 2, "acd"),
        (0.5, "selected", 0, "ab"),
        (0.5, "random", 1, "cd"),
        (0.5, "random", 2, "bc"),
        (0.25, "selected", 0, "a"),
        (0.25, "random", 1, "a"),
        (0.25, "random", 2, "a"),
    ]
    assert rows == [
        (share, kind, draw, [f"suite.Api.{name}" for name in names]) for share, kind, draw, names in expected
    ]


@pytest.mark.parametrize("rule", ["random-fill", "cover-twice", "most-new-values", "most-different"])
def test_named_filling_rule_uses_the_cover_when_it_fits(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], rule: str
) -> None:
    """Requirement: A named rule fills a feasible budget and honours a budget smaller than the cover."""
    recording = _recording(tmp_path / "rec")
    recording.write_meta({"spec": str(tmp_path / "spec.json"), "restcov_base_path": "/v2"})
    first = recording.records()[0]
    for name in ("e", "f", "g", "h"):
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1, first.exchanges))
    extra = Exchange(first.exchanges[0].request, HttpResponse(201, "", Headers(), Body(b'{"created":true}')))
    recording.save(RecordedTest(JavaTest("suite.Api", "h"), Outcome.PASSED, 1, [*first.exchanges, extra]))
    cli.main(
        [
            "select",
            "--recording",
            str(recording.folder),
            "--restcov",
            "fake.py",
            "--budgets",
            "cover",
            "62.5",
            "25",
            "--draws",
            "0",
            "--filling-rule",
            rule,
        ]
    )
    folder = recording.folder / "selection"
    saved = json.loads((folder / "selection.json").read_text())
    assert saved["filling_rule"] == rule
    assert rule in (folder / "report.md").read_text()
    floor, large, small = saved["versions"]
    assert len(floor["tests"]) == 4
    assert set(floor["tests"]) < set(large["tests"])
    assert (large["kept"], large["lost"]["all"]) == (5, 0)
    assert small["kept"] == 2 and small["lost"]["all"] > 0
    assert small["applied_rule"] == "fewest-requests" and small["floor_size"] == 4
    assert "eligible pool cover needs 4 tests" in (folder / "report.md").read_text()
    if rule in ("most-new-values", "most-different"):
        assert set(large["tests"]) - set(floor["tests"]) == {"suite.Api.h"}


def test_the_ceiling_uses_only_passing_tests_and_preserves_the_saved_study(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The default output keeps the saved study and its eligible pool."""
    recording = _recording(tmp_path / "rec")
    failed = JavaTest("suite.Api", "failed")
    recording.save(RecordedTest(failed, Outcome.FAILED, 1.0))
    args = ["--recording", str(recording.folder)]
    cli.main(["select", *args, "--passing-only", "--restcov", "restcov.py", "--budgets", "25", "--draws", "1"])
    path = recording.folder / "selection" / "selection.json"
    saved = json.loads(path.read_text())
    for row in saved["versions"]:
        row["code"] = jacoco.CodeKept(jacoco.CodeCounts(1), jacoco.CodeCounts(3)).to_dict()
    original = json.dumps(saved)
    path.write_text(original)
    recording.write_meta({"subject": "petstore", "code_coverage": True})
    monkeypatch.setattr(code.RecordingCode, "__init__", lambda self, recordings, jacoco, code: None)
    monkeypatch.setattr(
        code.RecordingCode, "lines", lambda self, tests: {t: ({2, 3} if t == failed else {1}) for t in tests}
    )
    plan = tmp_path / "plan.json"
    select = dict(name="Select", tests=["suite.Api.a", "suite.Api.b"], coverage=[], values=[], requests=2)
    plan.write_text(json.dumps({"versions": [select]}))
    cli.main(["code-ceiling", *args, "--plan", str(plan), "--jacoco", str(_jacoco_folder(tmp_path))])
    result = json.loads((recording.folder / "code-ceiling" / "selection.json").read_text())
    assert result["versions"][0]["code_ceiling"]["lines"] == 1
    assert result["plan_select"]["random_mean"] == 1
    assert len(result["plan_select"]["code_ceiling"]["tests"]) == 2
    assert path.read_text() == original


class FakePolicyRun:
    made: list["FakePolicyRun"] = []

    def __init__(self, recording: Recording, out: Recording, policy: str, writes: frozenset[str] = frozenset()) -> None:
        self.recording = recording
        self.out = out
        self.policy = policy
        self.writes = writes
        FakePolicyRun.made.append(self)

    def run(self, order: Any, env: dict[str, str], progress: Any = None) -> Any:
        self.order = order
        return FakeLog(self.policy)


@dataclass
class FakeLog:
    policy: str
    resets: tuple[()] = ()
    seconds: float = 1.0


def test_rerun_shuffles_the_recorded_order_with_the_seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rerun_module, "PolicyRun", FakePolicyRun)
    FakePolicyRun.made.clear()
    recording = _recording(tmp_path / "rec")
    cli.main(["rerun", "--recording", str(recording.folder), "--out", str(tmp_path / "w"), "--seed", "2"])
    cli.main(["rerun", "--recording", str(recording.folder), "--out", str(tmp_path / "o"), "--policy", "once"])

    shuffled, plain = FakePolicyRun.made
    assert shuffled.policy == "every-test"
    assert shuffled.order == RunOrder.of(recording).shuffled(2)
    assert plain.policy == "once"
    assert [test.method for test in plain.order.tests] == ["a", "b", "c", "d"]


def test_rerun_passes_each_named_write_to_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rerun_module, "PolicyRun", FakePolicyRun)
    FakePolicyRun.made.clear()
    recording = _recording(tmp_path / "rec")
    names = ["--write", "get /reset?all=1", "--write", "GET /refill"]
    cli.main(["rerun", "--recording", str(recording.folder), "--out", str(tmp_path / "w"), *names])
    cli.main(["rerun", "--recording", str(recording.folder), "--out", str(tmp_path / "o")])

    named, plain = FakePolicyRun.made
    assert named.writes == {"GET /reset", "GET /refill"}
    assert plain.writes == frozenset()
    with pytest.raises(SystemExit):
        cli.main(["rerun", "--recording", str(recording.folder), "--out", str(tmp_path / "x"), "--write", "/reset"])


def test_rerun_refuses_an_out_folder_inside_the_recording(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec")
    with pytest.raises(SystemExit, match="outside the recording"):
        cli.main(["rerun", "--recording", str(recording.folder), "--out", str(recording.folder / "w")])


def test_rerun_refuses_an_order_with_a_test_the_recording_lacks(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec")
    order = tmp_path / "order.txt"
    order.write_text("suite.Api.a\nsuite.Api.zzz\n")
    with pytest.raises(SystemExit, match="suite.Api.zzz"):
        cli.main(["rerun", "--recording", str(recording.folder), "--out", str(tmp_path / "w"), "--order", str(order)])


def test_compare_prints_the_counts_and_writes_every_difference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, other = _recording(tmp_path / "e"), _recording(tmp_path / "w")
    request = HttpRequest("POST", "/v2/a", Headers(), Body())
    exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
    other.save(RecordedTest(JavaTest("suite.Api", "a"), Outcome.PASSED, 1.0, [exchange]))
    out = tmp_path / "tables" / "compare.json"
    noise = ["--noise", str(base.folder), str(base.folder)]
    cli.main(["compare", "--base", str(base.folder), "--other", str(other.folder), *noise, "--out", str(out)])

    printed = capsys.readouterr().out
    assert json.loads(printed.splitlines()[0])["calls"] == 1
    assert "suite.Api.a" in printed
    assert json.loads(out.read_text())["differences"][0]["calls"] == [["GET /v2/a 200"], ["POST /v2/a 200"]]


def test_compare_refuses_a_folder_without_records(tmp_path: Path) -> None:
    base = _recording(tmp_path / "e")
    noise = ["--noise", str(base.folder), str(tmp_path / "typo")]
    with pytest.raises(SystemExit, match="typo"):
        cli.main(["compare", "--base", str(base.folder), "--other", str(base.folder), *noise])


def test_compare_prints_the_tests_that_differ_only_in_an_error_body_apart(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, other = _recording(tmp_path / "e"), _recording(tmp_path / "w")
    for run, trace in ((base, b"at x"), (other, b"at y")):
        answer = HttpResponse(500, "", Headers(), Body(trace))
        exchange = Exchange(HttpRequest("GET", "/v2/a", Headers(), Body()), answer)
        run.save(RecordedTest(JavaTest("suite.Api", "a"), Outcome.PASSED, 1.0, [exchange]))
    cli.main(["compare", "--base", str(base.folder), "--other", str(other.folder)])

    lines = capsys.readouterr().out.splitlines()
    assert json.loads(lines[0])["differ"] == 0
    assert lines[1:] == ["Only the body of a server error differs:", "  suite.Api.a"]


def _red_recording(tmp_path: Path) -> Recording:
    """Two red tests fail the same check, one fails another, and one green test reaches the same path."""
    (tmp_path / "spec.json").write_text(json.dumps({"paths": {"/orders": {"get": {}}}}))
    recording = Recording(tmp_path / "red")
    recording.write_meta({"spec": str(tmp_path / "spec.json")})
    messages = {"green": None, "first": "expected [400]", "second": "expected [400]", "third": "expected [401]"}
    for name, message in messages.items():
        exchange = Exchange(HttpRequest("GET", "/orders", Headers(), Body()), HttpResponse(200, "", Headers(), Body()))
        outcome = Outcome.PASSED if message is None else Outcome.FAILED

        # The second request of `second` makes `first` the cheaper witness of the check they share.
        exchanges = [exchange] * (2 if name == "second" else 1)
        recording.save(RecordedTest(JavaTest("suite.Api", name), outcome, 1.0, exchanges))
        if message is not None:
            folder = recording.folder / "testng" / f"suite.Api.{name}"
            folder.mkdir(parents=True)
            (folder / "testng-results.xml").write_text(
                f'<testng-results><class name="suite.Api"><test-method name="{name}" status="FAIL">'
                f'<exception class="java.lang.AssertionError"><message>{message} but found [200]</message>'
                "</exception></test-method></class></testng-results>"
            )
    return recording


def test_disagreements_join_the_budget_study_and_the_minimum_cover(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: Select keeps one red test per distinct failed check, at a budget and in the cover."""
    recording = _red_recording(tmp_path)
    common = ["select", "--recording", str(recording.folder), "--restcov", "fake", "--traffic", "disagreements"]
    saved = recording.folder / "selection" / "selection.json"

    cli.main([*common, "--budgets", "cover", "25", "--draws", "2"])
    result = json.loads(saved.read_text())
    selected = {v["budget"]: v for v in result["versions"] if v["version"] == "selected"}
    assert result["traffic"] == {"disagreements": 2} and result["red"] == {"tests": 3, "items": 0}
    assert selected["cover"]["tests"] == ["suite.Api.first", "suite.Api.third"]
    assert selected["cover"]["traffic"] == {"disagreements": 2}
    assert selected[0.25]["kept"] == 1 and selected[0.25]["traffic"] == {"disagreements": 1}
    assert "Disagreements lost" in (recording.folder / "selection" / "report.md").read_text()

    cli.main([*common, "--objective", "tests"])
    group = json.loads(saved.read_text())["groups"]["Select"]
    assert group["tests"] == ["suite.Api.first", "suite.Api.third"] and group["traffic"] == {"disagreements": 2}

    cli.main([*common, "--budgets", "cover", "--passing-only"])
    passing = json.loads(saved.read_text())["versions"][0]
    assert passing["tests"] == ["suite.Api.green"] and passing["traffic"] == {"disagreements": 0}

    # No passing test shows a disagreement, so the minimum cover of the passing pool must not ask for one.
    cli.main([*common, "--objective", "tests", "--passing-only"])
    groups = json.loads(saved.read_text())["groups"]
    assert groups["Select"]["tests"] == ["suite.Api.green"] and groups["Select"]["traffic"] == {"disagreements": 0}
    assert groups["Original"]["traffic"] == {"disagreements": 2}


@pytest.mark.parametrize("options", [["--objective", "tests"], ["--traffic-share", "0.5"], ["--draws", "2"]])
def test_a_minimum_cover_still_refuses_the_options_of_the_budget_study(options: list[str]) -> None:
    """Requirement: Only families next to budgets join the budget study."""
    budgets = [] if options[0] == "--draws" else ["--budgets", "50"]
    with pytest.raises(SystemExit, match="apply only to the fixed budget study"):
        cli.main(["select", "--recording", "missing", "--traffic", "disagreements", *budgets, *options])


def _labels_file(folder: Path, **tests: dict[str, Any]) -> Path:
    path = folder / "labels.json"
    path.write_text(json.dumps({"fault_labels": ["Bug"], "groupings": ["as made"], "tests": tests}))
    return path


def test_known_bugs_scores_the_saved_select_run_next_to_it_and_leaves_it_alone(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: The score comes from the saved picks, without RESTCov and without a new pick."""
    fake, _ = restcov
    recording = _recording(tmp_path / "rec")
    args = ["--recording", str(recording.folder)]
    cli.main(["select", *args, "--restcov", "restcov.py", "--budgets", "50", "--draws", "3"])
    saved = recording.folder / "selection" / "selection.json"
    before = saved.read_text()
    fake.measured.clear()
    bug = {"label": "Bug", "faults": {"as made": "F1"}}
    labels = _labels_file(tmp_path, **{"suite.Api.a": bug, "suite.Api.b": bug, "suite.Api.c": {"label": "Wrong Input"}})
    capsys.readouterr()

    cli.main(["known-bugs", *args, "--labels", str(labels)])

    assert fake.measured == [] and saved.read_text() == before
    result = json.loads((recording.folder / "known-bugs" / "known-bugs.json").read_text())
    assert result["full"]["faults"] == {"as made": 1}
    picks = {(v["version"], v["draw"]): v["tests"] for v in json.loads(before)["versions"]}
    assert len(result["versions"]) == len(picks) == 7
    for version in result["versions"]:
        kept = set(picks[version["version"], version["draw"]])
        assert version["faults"]["as made"] == int(bool(kept & {"suite.Api.a", "suite.Api.b"}))
        assert version["labelled"]["Bug"] == len(kept & {"suite.Api.a", "suite.Api.b"})
    printed = capsys.readouterr().out
    assert "| 100% | 4 | Full suite | 1 | 2 | 1 | 1 |" in printed
    assert printed.strip() == (recording.folder / "known-bugs" / "report.md").read_text().strip()


def test_known_bugs_takes_another_saved_run_and_another_output_folder(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec")
    saved = tmp_path / "elsewhere.json"
    version = {"version": "selected", "budget": 0.25, "draw": 0, "tests": ["suite.Api.a"]}
    saved.write_text(json.dumps({"versions": [version]}))
    labels = _labels_file(tmp_path, **{"suite.Api.a": {"label": "Bug", "faults": {"as made": "F1"}}})
    out = tmp_path / "out"
    cli.main(["known-bugs", "--recording", str(recording.folder), "--labels", str(labels), "--selection", str(saved)])
    cli.main(
        ["known-bugs", "--recording", str(recording.folder), "--labels", str(labels), "--selection", str(saved)]
        + ["--out", str(out)]
    )
    assert "| 25% | 1 | Selected | 1 | 1 | 0 |" in (out / "report.md").read_text()
    assert (out / "report.md").read_text() == (recording.folder / "known-bugs" / "report.md").read_text()
    assert not (recording.folder / "selection").exists()


def test_known_bugs_stops_with_a_message_without_a_saved_run_or_with_labels_that_do_not_fit(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec")
    labels = _labels_file(tmp_path, **{"suite.Api.gone": {"label": "Wrong Input"}})
    args = ["known-bugs", "--recording", str(recording.folder), "--labels", str(labels)]
    with pytest.raises(SystemExit, match="Run `lesstests select` on the recording first"):
        cli.main(args)
    saved = recording.folder / "selection" / "selection.json"
    saved.parent.mkdir()
    saved.write_text(json.dumps({"versions": []}))
    with pytest.raises(SystemExit, match="`suite.Api.gone` has a label but is not a test of the suite"):
        cli.main(args)
    with pytest.raises(SystemExit, match="No such file"):
        cli.main([*args[:-1], str(tmp_path / "missing.json")])
    labels.write_text(json.dumps({"fault_labels": ["Bug"], "groupings": ["g"], "tests": {"suite.Api.a": {}}}))
    with pytest.raises(SystemExit, match="`suite.Api.a` has no label"):
        cli.main(args)
    assert not (recording.folder / "known-bugs").exists()


def _valued_recording(folder: Path) -> Recording:
    recording = Recording(folder)
    for name, target in (("a", "/v2/a?on=true"), ("b", "/v2/a")):
        request = HttpRequest("GET", target, Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, [exchange]))
    spec = {
        "swagger": "2.0",
        "basePath": "/v2",
        "paths": {"/a": {"get": {"parameters": [{"name": "on", "in": "query", "type": "boolean"}]}}},
    }
    (folder / "spec.json").write_text(json.dumps(spec))
    meta = {"subject": "petstore", "suite": "single-agent", "package": "generations.single_agent"}
    recording.write_meta({**meta, "project": str(folder / "petstore"), "spec": str(folder / "spec.json")})
    return recording


def test_select_counts_parameter_values_and_keeps_them_on_request(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    """Requirement: Select counts the values in memory, writes none, and the option puts them in the program."""
    recording = _valued_recording(tmp_path / "rec")
    args = ["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--budgets", "50"]
    args += ["--draws", "1"]
    cli.main(args)
    saved = json.loads((recording.folder / "coverage" / "coverage.json").read_text())
    assert "parameter_value" not in saved["totals"]
    assert all(pair[0] != "parameter_value" for pair in saved["tests"]["suite.Api.a"])
    assert not (recording.folder / "coverage" / ParameterValues.FILE).exists()
    result = json.loads((recording.folder / "selection" / "selection.json").read_text())
    assert result["parameter_values"] is False and result["full"]["parameter_value"] == 1

    cli.main([*args, "--parameter-values"])
    result = json.loads((recording.folder / "selection" / "selection.json").read_text())
    selected = next(version for version in result["versions"] if version["version"] == "selected")
    assert result["parameter_values"] is True and selected["tests"] == ["suite.Api.a"]


def test_coverage_saves_parameter_values_apart_and_reads_never_write(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: Only `coverage` writes, and `coverage.json` stays in the format older versions read."""
    recording = _valued_recording(tmp_path / "rec")
    cli.main(["coverage", "--recording", str(recording.folder), "--restcov", "restcov.py"])
    folder = recording.folder / "coverage"
    saved = json.loads((folder / "coverage.json").read_text())
    assert set(saved["totals"]) == {criterion.value for criterion in Criterion.restcov()}
    values = json.loads((folder / ParameterValues.FILE).read_text())
    assert values["documented"] == 2 and values["tests"]["suite.Api.a"] == ["GET /a query:on=true"]

    # A file of the first version of this branch held the values in coverage.json. It is read as seven criteria.
    saved["tests"]["suite.Api.b"].append(["parameter_value", "GET /a query:on=false"])
    (folder / "coverage.json").write_text(json.dumps(saved))
    before = {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}
    capsys.readouterr()
    for command in (["select", "--budgets", "50", "--draws", "1"], ["select", "--objective", "tests"]):
        cli.main([*command, "--recording", str(recording.folder), "--restcov", "restcov.py"])
    cli.main(["plan", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(tmp_path / "plan")])
    assert {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()} == before
    assert "in memory" not in capsys.readouterr().out
    cli.main(["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--budgets", "50"])
    result = json.loads((recording.folder / "selection" / "selection.json").read_text())
    assert result["full"]["parameter_value"] == 1


def _leak_recording(folder: Path) -> Recording:
    """Two tests reach the same RESTCov items. Only the dearer one sends a parameter value, in a header."""
    recording = Recording(folder)
    sends = {"cheap": [()], "dear": [(("X-On", "true"),), ()], "other": [()]}
    for name, headers in sends.items():
        target = "/v2/b" if name == "other" else "/v2/a"
        exchanges = [
            Exchange(HttpRequest("GET", target, Headers(pairs), Body()), HttpResponse(200, "OK", Headers(), Body()))
            for pairs in headers
        ]
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, exchanges))
    header = {"name": "X-On", "in": "header", "type": "boolean"}
    spec = {"swagger": "2.0", "basePath": "/v2", "paths": {"/a": {"get": {"parameters": [header]}}, "/b": {"get": {}}}}
    (folder / "spec.json").write_text(json.dumps(spec))
    meta = {"subject": "petstore", "suite": "single-agent", "package": "generations.single_agent"}
    recording.write_meta({**meta, "project": str(folder / "petstore"), "spec": str(folder / "spec.json")})
    return recording


@pytest.mark.parametrize(
    "extra",
    [
        ["--budgets", "cover", "--draws", "0"],
        ["--objective", "tests"],
        ["--budgets", "67", "--draws", "0", "--filling-rule", "random-fill"],
        ["--budgets", "67", "--draws", "0", "--filling-rule", "cover-twice"],
        ["--budgets", "67", "--draws", "0", "--filling-rule", "most-new-values"],
        ["--budgets", "67", "--draws", "0", "--filling-rule", "most-different"],
    ],
)
def test_parameter_values_stay_out_of_every_default_pick(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], extra: list[str]
) -> None:
    """Requirement: The cover budget, the minimum cover and every filling rule keep the cheap test."""
    recording = _leak_recording(tmp_path / "rec")
    cli.main(["select", "--recording", str(recording.folder), "--restcov", "restcov.py", *extra])
    result = json.loads((recording.folder / "selection" / "selection.json").read_text())
    if "groups" in result:
        picked = result["groups"]["Select"]["tests"]
    else:
        assert result["totals"]["parameter_value"] == 2
        picked = next(version["tests"] for version in result["versions"] if version["version"] == "selected")
    assert sorted(picked) == ["suite.Api.cheap", "suite.Api.other"]


def test_plan_keeps_parameter_values_out_of_select(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _leak_recording(tmp_path / "rec")
    out = tmp_path / "plan"
    cli.main(["plan", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(out)])
    versions = json.loads((out / "plan.json").read_text())["versions"]
    assert sorted(versions[1]["tests"]) == ["suite.Api.cheap", "suite.Api.other"]


def test_merge_gets_coverage_without_parameter_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    seen: list[SuiteCoverage] = []

    class SpyStudy:
        def __init__(self, recording: Recording, restcov: object, coverage: SuiteCoverage, *rest: object) -> None:
            seen.append(coverage)

        def run(self, out: Path) -> Any:
            raise SystemExit("stop after the coverage was handed over")

    monkeypatch.setattr(merge_study, "MergeStudy", SpyStudy)
    recording = _leak_recording(tmp_path / "rec")
    with pytest.raises(SystemExit, match="stop after"):
        args = ["merge", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(tmp_path / "m")]
        cli.main(args)
    assert not seen[0].has_values
    assert all(item.criterion is not Criterion.PARAMETER_VALUE for item in seen[0].full.items)


@pytest.mark.parametrize("extra", [["--objective", "tests"], []])
def test_select_refuses_parameter_values_it_cannot_keep(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], extra: list[str]
) -> None:
    recording = _recording(tmp_path / "rec")
    with pytest.raises(SystemExit, match="Parameter values"):
        cli.main(["select", "--recording", str(recording.folder), "--restcov", "r.py", "--parameter-values", *extra])


def test_help_and_reduce_load_only_their_dependencies(tmp_path: Path) -> None:
    recording = tmp_path / "suite.jsonl"
    recording.write_text(
        '{"tests":["a"],"outcomes":{"a":"passed"}}\n{"test":"a","method":"GET","target":"/","status":200}\n'
    )
    script = """
import sys
from lesstests.cli import main

try:
    main(["--help"])
except SystemExit as error:
    assert error.code == 0
assert not {"numpy", "scipy", "lesstests.suite.pick", "lesstests.record.proxy"} & sys.modules.keys()
main(["reduce", "--recording", sys.argv[1], "--out", sys.argv[2]])
unused = {"scipy.stats", "lesstests.answers", "lesstests.bench.benchmark", "lesstests.merge.merge_and_plan"}
assert unused.isdisjoint(sys.modules)
"""
    subprocess.run([sys.executable, "-c", script, recording, tmp_path / "out"], check=True)
    assert (tmp_path / "out" / "cover.txt").read_text() == "a\n"


def test_budget_traffic_combines_with_parameter_values_and_baselines(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _red_recording(tmp_path)
    cli.main(
        [
            "select",
            "--recording",
            str(recording.folder),
            "--restcov",
            "fake",
            "--traffic",
            "disagreements",
            "--budgets",
            "cover",
            "--parameter-values",
            "--baselines",
            "greedy",
            "tied",
            "--draws",
            "2",
        ]
    )
    folder = recording.folder / "selection"
    result = json.loads((folder / "selection.json").read_text())
    assert result["parameter_values"]
    assert result["traffic"] == {"disagreements": 2}
    assert [v["version"] for v in result["versions"]] == ["selected", "greedy", "tied", "tied"]
    assert all(
        v["tests"] == ["suite.Api.first", "suite.Api.third"] for v in result["versions"] if v["version"] != "greedy"
    )
    report = (folder / "report.md").read_text().split("## What the red tests show")[1]
    assert "| Greedy | 1 | 0 | 1 | 1 |" in report
    assert "| Tied picks (" in report


def test_boundary_prints_its_budget_and_needs_live_before_it_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: The boundary command starts nothing without consent, and reports the measures with it."""
    recording = make_recording(tmp_path / "rec")
    cli.CoverageCommand.coverage(recording, FakeRestCov()).save(recording.folder / "coverage" / "coverage.json")
    kept = tmp_path / "kept.txt"
    kept.write_text(f"{GET_ORDER}\n\n{ADD_PET}\n")
    out = tmp_path / "out"
    args = ["boundary", "--recording", str(recording.folder), "--kept", str(kept), "--out", str(out)]
    args += ["--restcov", "restcov.py", "--two-way", "--final-runs", "2"]
    with pytest.raises(SystemExit, match="Pass --live"):
        cli.main(args)
    assert '"values_to_try": 6' in capsys.readouterr().out and not out.exists()
    with pytest.raises(SystemExit) as rejected:
        cli.main([*args, "--liv"])
    assert rejected.value.code == 2

    session = FakeSession(recording)
    monkeypatch.setattr(restcov_module, "RestCov", lambda script, spec, base_path=None: FakeRestCov())
    monkeypatch.setattr(BoundarySession, "open", lambda recording, output, env: session.open())
    cli.main([*args, "--live"])
    assert session.opened == 1 and len(session.ran) == 6 + 2 * 2
    data = json.loads((out / "boundary.json").read_text())
    assert data["arm"] == "Boundary, two way" and data["values"]["kept"] == 4
    assert (out / "runs" / GET_ORDER).is_dir()
    assert "# Boundary values: Boundary, two way" in (out / "report.md").read_text()

    # Without consent the command still reports when the store holds every run it needs.
    again = [*args[:6], str(tmp_path / "again"), *args[7:], "--store", str(out / "runs")]
    cli.main(again)
    assert session.opened == 1 and json.loads((tmp_path / "again" / "boundary.json").read_text())["trials"]

    # Random values with a seed share the store and the final runs of the unchanged plans.
    cli.main([*args, "--live", "--random", "4", "--store", str(out / "runs"), "--list-items", "1"])
    assert json.loads((out / "boundary.json").read_text())["arm"] == "Random values, seed 4, two way"


def test_boundary_names_an_unknown_test_and_rejects_an_empty_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = make_recording(tmp_path / "rec")
    kept = tmp_path / "kept.txt"
    out = tmp_path / "out"
    args = ["boundary", "--recording", str(recording.folder), "--kept", str(kept), "--out", str(out)]
    for text, reason in [("gone.test", "holds no test gone.test"), ("", "kept list is empty")]:
        kept.write_text(text)
        with pytest.raises(SystemExit) as stopped:
            cli.main(args)
        assert stopped.value.code == 2 and reason in capsys.readouterr().err
        assert not out.exists()


def test_boundary_explains_skipped_values_in_the_budget_and_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = make_recording(tmp_path / "rec")
    spec = Path(recording.meta()["spec"])
    raw = json.loads(spec.read_text())
    raw["paths"]["/store/order/{orderId}"]["get"]["parameters"][0]["format"] = "custom"
    spec.write_text(json.dumps(raw))
    kept = tmp_path / "kept.txt"
    kept.write_text(GET_ORDER)
    out = tmp_path / "out"
    args = ["boundary", "--recording", str(recording.folder), "--kept", str(kept), "--out", str(out)]
    args += ["--restcov", "restcov.py", "--final-runs", "1"]
    with pytest.raises(SystemExit, match="Pass --live"):
        cli.main(args)
    assert "unsupported format" in capsys.readouterr().out
    session = FakeSession(recording)
    monkeypatch.setattr(restcov_module, "RestCov", lambda script, spec, base_path=None: FakeRestCov())
    monkeypatch.setattr(BoundarySession, "open", lambda recording, output, env: session.open())
    cli.main([*args, "--live"])
    data = json.loads((out / "boundary.json").read_text())
    assert data["trials"] == [] and list(data["skipped"].values()) == ["unsupported format"]
    assert "unsupported format" in (out / "report.md").read_text()
    assert len(session.ran) == 1


def test_coverage_and_selection_keep_only_current_results(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _merge_ready_recording(tmp_path)
    args = ["--recording", str(recording.folder), "--restcov", "restcov.py"]
    cli.main(["coverage", *args])
    values = recording.folder / "coverage" / "parameter-values.json"
    assert values.exists()
    spec = Path(recording.meta()["spec"])
    spec.rename(tmp_path / "moved.json")
    cli.main(["coverage", *args])
    assert not values.exists()
    for budget in ("50", "25"):
        cli.main(["select", *args, "--draws", "1", "--budgets", budget])
    logs = recording.folder / "selection" / "logs"
    assert (logs / "selected-25-0.tar.gz").exists()
    assert not (logs / "selected-50-0.tar.gz").exists()
    assert len(recording.records()) == 4


def test_select_does_not_mix_old_budget_logs_with_a_new_study(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _recording(tmp_path / "rec")
    args = ["select", "--recording", str(recording.folder), "--restcov", "restcov.py", "--draws", "1"]
    for budget in ("50", "25"):
        cli.main([*args, "--budgets", budget])
    logs = recording.folder / "selection" / "logs"
    assert (logs / "selected-25-0.tar.gz").exists()
    assert not (logs / "selected-50-0.tar.gz").exists()


@pytest.mark.parametrize("kind", ["bench", "merge"])
def test_plan_protects_existing_results_before_changing_metadata(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]], kind: str
) -> None:
    recording = _merge_ready_recording(tmp_path)
    out = tmp_path / "plan"
    args = ["plan", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(out)]
    cli.main(args)
    saved = out / ("bench/runs/plan.json" if kind == "bench" else "merges.json")
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_text('{"Original": ["different"]}')
    original = (out / "meta.json").read_bytes()
    with pytest.raises(ValueError, match="another --out"):
        cli.main(args)
    assert (out / "meta.json").read_bytes() == original
    assert saved.read_text() == '{"Original": ["different"]}'


def test_plan_can_repeat_over_matching_benchmark_without_touching_runs(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _merge_ready_recording(tmp_path)
    out = tmp_path / "plan"
    args = ["plan", "--recording", str(recording.folder), "--restcov", "restcov.py", "--out", str(out)]
    cli.main(args)
    versions = json.loads((out / "plan.json").read_text())["versions"]
    runs = out / "bench/runs"
    runs.mkdir(parents=True)
    (runs / "plan.json").write_text(json.dumps({row["name"]: row["tests"] for row in versions}))
    measured = runs / "round-1-original.json"
    measured.write_text("measured")
    cli.main(args)
    assert measured.read_text() == "measured"


def test_prerequisites_count_toward_every_pick_and_failures_are_distinct(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    recording = _recording(tmp_path / "rec")
    (recording.folder / "spec.json").write_text('{"paths": {}}')
    # Two setup steps without items must come along to cover a. One was red when recorded.
    for name, outcome in [("setup", Outcome.FAILED), ("start", Outcome.PASSED)]:
        recording.save(RecordedTest(JavaTest("suite.Api", name), outcome, 1))
    requires = {"suite.Api.a": ["suite.Api.start"], "suite.Api.start": ["suite.Api.setup"]}
    path = tmp_path / "needs.json"
    path.write_text(json.dumps({"requires": requires, "failed_alone": ["suite.Api.a", "suite.Api.b"]}))
    args = ["--recording", str(recording.folder), "--restcov", "fake", "--prerequisites", str(path)]
    out = tmp_path / "plan"
    cli.main(["plan", *args, "--objective", "tests", "--out", str(out)])
    cli.main(["select", *args, "--objective", "tests"])
    selection = recording.folder / "selection"
    selected = json.loads((selection / "selection.json").read_text())["groups"]["Select"]
    plan = json.loads((out / "plan.json").read_text())
    assert plan["versions"][1] == selected
    assert len(selected["tests"]) == 6 and selected["failed_alone"] == 2
    for report in [out / "plan.md", selection / "report.md"]:
        assert "Select kept 2 tests that did not pass alone" in report.read_text()

    cli.main(["select", *args, "--budgets", "50", "cover"])
    study = json.loads((selection / "selection.json").read_text())
    half, cover = study["versions"]
    assert half["tests"] == ["suite.Api.b", "suite.Api.c", "suite.Api.d"]
    assert half["red"]["tests"] == 0 and half["failed_alone"] == 1
    assert cover["tests"] == selected["tests"]
    assert study["named"][0]["tests"] == selected["tests"]
    assert "50% | 1 |" in (selection / "report.md").read_text()

    cli.main(["select", *args, "--passing-only", "--budgets", "100"])
    study = json.loads((selection / "selection.json").read_text())
    assert study["pool"] == 3 and study["versions"][0]["tests"] == half["tests"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"requires":{"suite.Api.a":["unknown"]}}', "unknown"),
        ('{"requires":{"suite.Api.a":["suite.Api.a"]}}', "cycle"),
        ('{"requires":{"suite.Api.a":["suite.Api.b"],"suite.Api.b":["suite.Api.a"]}}', "cycle"),
        ('{"requires":{"suite.Api.a":"suite.Api.b"}}', "list"),
        ('{"requires":{},"requires":{}}', "Repeated"),
        ('{"requires":{},"failed_alone":["other"]}', "other"),
        ('{"require":{}}', "requires"),
        ('{"requires":{}}', "failed_alone"),
    ],
)
def test_invalid_prerequisites_stop_before_selection(tmp_path: Path, text: str, message: str) -> None:
    recording = _recording(tmp_path / "rec")
    recording.write_meta({"reset": "every class"})
    path = tmp_path / "needs.json"
    path.write_text(text)
    with pytest.raises(SystemExit, match=message):
        cli.main(["select", "--recording", str(recording.folder), "--prerequisites", str(path)])


def test_isolated_failures_default_to_every_test_recording_and_survive_plan_load(
    tmp_path: Path, restcov: tuple[FakeRestCov, list[tuple[Path, Path]]]
) -> None:
    from lesstests.bench.versions import VersionPlan

    recording = _recording(tmp_path / "rec")
    (recording.folder / "spec.json").write_text('{"paths": {}}')
    record = recording.records()[0]
    record.outcome = Outcome.FAILED
    recording.save(record)
    path = tmp_path / "needs.json"
    path.write_text('{"requires": {}}')
    args = ["--recording", str(recording.folder), "--restcov", "fake", "--prerequisites", str(path)]
    out = tmp_path / "plan"
    cli.main(["plan", *args, "--out", str(out)])
    plan = VersionPlan.load(out / "plan.json")
    assert plan.versions[1].failed_alone == 1
    assert "Select kept 1 test that did not pass alone" in plan.markdown()
    plan.save(out / "again.json")
    assert (out / "again.json").read_bytes() == (out / "plan.json").read_bytes()
    with pytest.raises(SystemExit, match="Selected only"):
        cli.main(["select", *args, "--draws", "2"])


@pytest.mark.parametrize("meta", [{"image": "live API"}, {"policy": "once"}])
def test_shared_service_needs_a_separate_failure_list(tmp_path: Path, meta: dict[str, str]) -> None:
    recording = _recording(tmp_path / "rec")
    recording.write_meta(meta)
    path = tmp_path / "needs.json"
    path.write_text('{"requires": {}}')
    with pytest.raises(SystemExit, match="failed_alone"):
        cli.main(["plan", "--recording", str(recording.folder), "--prerequisites", str(path), "--out", "unused"])
