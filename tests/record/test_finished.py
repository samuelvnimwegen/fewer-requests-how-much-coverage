from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from lesstests import cli
from lesstests.coverage.jacoco import AgentCoverage
from lesstests.record.discovery import ResumeDiscovery
from lesstests.record.proxy import RecordingProxy
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.record.test_recorder import Recorder
from lesstests.subject.java import (
    JavaSuite,
    JavaTest,
    JUnitSuite,
    JvmRunner,
    MavenProject,
    Outcome,
    ProjectCopy,
    RunResult,
)
from lesstests.subject.service import DockerService
from lesstests.subject.subjects import Runners

TEST = JavaTest("generations.Api", "a")


def _finished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Recording, Path, list[str]]:
    project = tmp_path / "source"
    source = project / "single_agent" / "Api.java"
    source.parent.mkdir(parents=True)
    source.write_text("package generations; class Api { @Test public void a() {} }")
    rec = Recording(tmp_path / "recording")
    args = [
        "record",
        "--subject",
        "vampi",
        "--suite",
        "single-agent",
        "--project",
        str(project),
        "--out",
        str(rec.folder),
    ]

    def prepare(proj: MavenProject) -> None:
        ProjectCopy(proj.source, proj.workdir, proj.overlays, ("target", ".git")).make()
        (proj.workdir / "classpath.txt").write_text("generated")
        root = proj.test_roots[0]
        (root / "generations").mkdir(parents=True)
        (root / "generations/Api.class").write_bytes(b"\xca\xfe\xba\xbe")
        (root / "Other.class").write_bytes(b"\xca\xfe\xba\xbe")

    monkeypatch.setattr(MavenProject, "prepare", prepare)
    rec.save(RecordedTest(TEST, Outcome.SKIPPED, 1))
    with patch.object(DockerService, "start", side_effect=AssertionError):
        cli.main(args)
    return rec, source, args


def test_finished_skips_build_listener_proxy_and_service_and_reports_skips(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rec, _, args = _finished(tmp_path, monkeypatch)
    capsys.readouterr()
    rec.write_meta({**rec.meta(), "finished": "then"})
    with (
        patch.object(MavenProject, "prepare", side_effect=AssertionError),
        patch.object(Runners, "of", side_effect=AssertionError),
        patch.object(RecordingProxy, "__enter__", side_effect=AssertionError),
        patch.object(DockerService, "start", side_effect=AssertionError),
    ):
        cli.main(args)
        assert "generations.Api.a" in capsys.readouterr().out
        assert rec.meta()["finished"] == "then"
        rec.write_meta({**rec.meta(), "image": "different"})
        with pytest.raises(ValueError, match="image"):
            cli.main(args)


def test_finished_still_checks_records_and_current_overlay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rec, source, args = _finished(tmp_path, monkeypatch)
    with patch.object(MavenProject, "prepare", side_effect=AssertionError):
        next(rec.tests_folder.glob("*.json")).write_text("{")
        with pytest.raises(ValueError, match="not a test record"):
            cli.main(args)
        source.write_text(source.read_text().replace("a()", "b()"))
        with pytest.raises(ValueError, match="generations.Api.a"):
            cli.main(args)


def test_new_test_builds_and_gets_all_skip_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rec, source, args = _finished(tmp_path, monkeypatch)
    source.write_text(source.read_text()[:-1] + "@Test public void b() {} }")
    b = JavaTest("generations.Api", "b")
    with (
        patch.object(DockerService, "start") as start,
        patch.object(DockerService, "stop"),
        patch.object(DockerService, "reset") as reset,
        patch.object(RecordingProxy, "__enter__"),
        patch.object(RecordingProxy, "__exit__"),
        patch.object(JvmRunner, "run", return_value=RunResult(Outcome.SKIPPED, 1)) as run,
    ):
        cli.main(args)
    start.assert_called_once()
    assert reset.call_count == 4
    assert [call.args[0] for call in run.call_args_list] == [b] * 4
    assert rec.skipped() == [TEST, b]


def test_junit_uses_discovery_only_for_matching_inputs(tmp_path: Path) -> None:
    source, copy = tmp_path / "source", tmp_path / "copy"
    for folder in (source, copy):
        folder.mkdir()
        (folder / "test.java").write_text("first")
    (copy / "target/test-classes").mkdir(parents=True)
    (copy / "target/test-classes/Api.class").touch()
    (copy / "classpath.txt").write_text("generated")
    built = MavenProject(source, copy)
    suite = JUnitSuite(built, "generations")
    with patch.object(JUnitSuite, "tests", return_value=[TEST]) as discover:
        assert ResumeDiscovery.tests(source, built, (), suite) == [TEST]
        (source / "test.java").write_text("other")
        assert ResumeDiscovery.tests(source, built, (), suite) is None
        discover.assert_called_once()
    (source / "test.java").write_text("first")
    with patch.object(JUnitSuite, "tests", side_effect=RuntimeError):
        assert ResumeDiscovery.tests(source, built, (), suite) is None


def test_finished_with_coverage_checks_dumps_and_only_starts_for_missing_idle(tmp_path: Path) -> None:
    rec = Recording(tmp_path)
    rec.save(RecordedTest(TEST, Outcome.PASSED, 1))
    rec.write_meta({"finished": "then", "code_coverage": True})
    service, proxy, code = Mock(), Mock(spec=RecordingProxy), Mock(spec=AgentCoverage)
    proxy.__enter__ = Mock()
    proxy.__exit__ = Mock(return_value=False)
    code.facts.return_value = {"code_coverage": True}
    code.on = code.needs_idle = True
    recorder = Recorder(JavaSuite(tmp_path, "generations"), Mock(), service, proxy, rec, code=code)
    with pytest.raises(FileNotFoundError, match="generations.Api.a"):
        recorder.run({}, tests=[TEST])
    rec.exec_of(TEST).parent.mkdir(parents=True)
    rec.exec_of(TEST).touch()
    code.needs_idle = False
    recorder.run({}, tests=[TEST])
    service.start.assert_not_called()
    code.needs_idle = True
    recorder.run({}, tests=[TEST])
    service.start.assert_called_once()
    code.idle.assert_called_once_with(rec.idle_file)
    rec.idle_file.touch()
    recorder.run({}, tests=[TEST])
    service.start.assert_called_once()


@pytest.mark.parametrize("change", ["project", "classes", "classpath", "build", "source", "copy"])
def test_finished_repairs_copy_for_later_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    rec, source, args = _finished(tmp_path, monkeypatch)
    copy = rec.project_folder
    if change == "project":
        copy.rename(tmp_path / "old")
    elif change == "classes":
        (copy / "target/test-classes/generations/Api.class").unlink()
    elif change == "classpath":
        (copy / "classpath.txt").unlink()
    elif change == "build":
        (source.parents[1] / "pom.xml").write_text("changed")
    elif change == "source":
        source.write_text(source.read_text().replace("a() {}", "a() { check(); }"))
    else:
        (copy / "src/test/java/generations/Api.java").write_text("stale")
    with (
        patch.object(MavenProject, "prepare", autospec=True, side_effect=MavenProject.prepare) as prepare,
        patch.object(DockerService, "start", side_effect=AssertionError),
    ):
        cli.main(args)
        prepare.assert_called_once()
        cli.main(args)
        prepare.assert_called_once()
    assert (copy / "src/test/java/generations/Api.java").read_bytes() == source.read_bytes()
