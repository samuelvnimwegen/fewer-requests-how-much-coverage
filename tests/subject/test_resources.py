import subprocess
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from lesstests import cli
from lesstests.record.proxy import RecordingProxy
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, JvmRunner, JvmSettings, MavenProject, Outcome
from lesstests.subject.resources import MemoryLimits
from lesstests.subject.service import ContainerMemory, DockerService, HealthCheck, RemoteService
from lesstests.subject.subjects import FINERACT, VAMPI, Connection


def _write_test(project: Path) -> None:
    folder = project / "src/test/java/generations"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Api.java").write_text("package generations; class Api { @Test public void a() {} }")


def _args(tmp_path: Path) -> list[str]:
    _write_test(tmp_path / "source")
    return [
        "record",
        "--subject",
        "vampi",
        "--suite",
        "multi-agent",
        "--project",
        str(tmp_path / "source"),
        "--out",
        str(tmp_path / "rec"),
    ]


def _prepare(project: MavenProject) -> None:
    _write_test(project.workdir)
    (project.workdir / "classpath.txt").write_text("tests.jar")


def _result(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
    reports = Path(command[command.index("-d") + 1])
    xml = '<class name="generations.Api"><test-method name="a" status="PASS"/></class>'
    (reports / "testng-results.xml").write_text(f"<testng-results>{xml}</testng-results>")
    return subprocess.CompletedProcess(command, 0, "test", "")


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> Mock:
    monkeypatch.setenv("LESSTESTS_LANE", "0")
    monkeypatch.setattr(RecordingProxy, "__enter__", Mock())
    monkeypatch.setattr(RecordingProxy, "__exit__", Mock(return_value=False))
    monkeypatch.setattr(MavenProject, "prepare", _prepare)
    monkeypatch.setattr(HealthCheck, "wait", Mock())
    docker = Mock()
    monkeypatch.setattr(DockerService, "_docker", docker)
    return docker


def test_record_checks_the_limited_container_and_refuses_a_mixed_resume(tmp_path: Path, offline: Mock) -> None:
    rec = Recording(tmp_path / "rec")
    args = _args(tmp_path)
    limited = [*args, "--app-memory-mib", "512", "--test-heap-mib", "128"]
    with (
        patch.object(subprocess, "run", side_effect=_result) as run,
        patch.object(subprocess, "check_output", return_value="true false 536870912\n") as inspect,
    ):
        cli.main(limited)
        assert rec.records()[0].outcome == Outcome.PASSED
        assert rec.meta()["memory_limits"] == {"app_mib": 512, "test_heap_mib": 128}
        docker_run = next(call.args for call in offline.call_args_list if call.args[0] == "run")
        assert "--tmpfs" in docker_run
        assert docker_run[docker_run.index("--memory") + 1] == "512m"
        assert docker_run[docker_run.index("--memory-swap") + 1] == "512m"
        assert inspect.call_args.args[0][-1] == "lesstests-vampi"
        command = run.call_args.args[0]
        assert command.index("-Xmx128m") < command.index("-cp")
        assert "-XX:+ExitOnOutOfMemoryError" in command
        cli.main(limited)
        run.assert_called_once()
        inspect.assert_called_once()
    with patch.object(MavenProject, "prepare", side_effect=AssertionError):
        for changed in [args, [*args, "--app-memory-mib", "512"], [*limited[:-1], "256"]]:
            with pytest.raises(ValueError, match="memory_limits"):
                cli.main(changed)


def test_default_record_has_no_extra_flags_or_checks(tmp_path: Path, offline: Mock) -> None:
    with (
        patch.object(subprocess, "run", side_effect=_result) as run,
        patch.object(subprocess, "check_output", side_effect=AssertionError),
    ):
        cli.main(_args(tmp_path))
        assert not any("-Xmx" in flag for flag in run.call_args.args[0])
        assert all("--memory" not in call.args for call in offline.call_args_list)
    rec = Recording(tmp_path / "rec")
    assert "memory_limits" not in rec.meta()
    with pytest.raises(ValueError, match="memory_limits"):
        cli.main([*_args(tmp_path), "--test-heap-mib", "64"])


@pytest.mark.parametrize("status", ["false true 536870912", "true false 0", "false false 536870912"])
def test_failed_container_check_stops_before_a_retry_or_save(tmp_path: Path, offline: Mock, status: str) -> None:
    args = [*_args(tmp_path), "--app-memory-mib", "512"]

    def skip(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        result = _result(command)
        report = Path(command[command.index("-d") + 1]) / "testng-results.xml"
        report.write_text(report.read_text().replace("PASS", "SKIP"))
        return result

    with (
        patch.object(subprocess, "run", side_effect=skip) as run,
        patch.object(subprocess, "check_output", return_value=status),
        pytest.raises(RuntimeError, match="memory check"),
    ):
        cli.main(args)
    run.assert_called_once()
    rec = Recording(tmp_path / "rec")
    assert not rec.records()
    assert "finished" not in rec.meta()
    assert offline.call_args.args[0] == "rm"
    with (
        patch.object(subprocess, "run", side_effect=_result),
        patch.object(subprocess, "check_output", return_value="true false 536870912"),
    ):
        cli.main(args)
    assert rec.records()[0].outcome == Outcome.PASSED


def test_database_and_application_limits_are_independent(offline: Mock) -> None:
    connection = FINERACT.connect({})
    verify = MemoryLimits(4096, 384).apply(connection)
    connection.service.start()
    database, app = [call.args for call in offline.call_args_list if call.args[0] == "run"]
    assert database[database.index("--memory") + 1] == "384m"
    assert app[app.index("--memory") + 1] == "4096m"
    assert any("-Xmx2G" in arg for arg in app)
    assert verify is not None
    with patch.object(
        subprocess, "check_output", side_effect=["true false 4294967296", "true false 402653184"]
    ) as inspect:
        verify()
    assert [call.args[0][-1] for call in inspect.call_args_list] == ["lesstests-fineract", "lesstests-fineract-db"]


@pytest.mark.parametrize("option", ["JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"])
def test_refuse_heap_overrides_without_echoing_env(option: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(option, "-Xmx64m -Dprivate=hidden")
    with pytest.raises(ValueError, match="conflicts") as error:
        MemoryLimits(test_heap=128).apply(VAMPI.connect({}))
    assert "hidden" not in str(error.value)
    assert JvmSettings().heap_arguments(["-Xmx512m"]) == []


def test_reject_inapplicable_limits_and_project_conflicts() -> None:
    with pytest.raises(ValueError, match="database container"):
        MemoryLimits(database=128).apply(VAMPI.connect({}))
    with pytest.raises(ValueError, match="application container"):
        MemoryLimits(app=128).apply(Connection(RemoteService("example.org"), Mock(), JvmSettings()))
    with pytest.raises(ValueError, match="at least"):
        ContainerMemory(5)
    with pytest.raises(ValueError, match="positive"):
        MemoryLimits(test_heap=0).apply(VAMPI.connect({}))
    with pytest.raises(ValueError, match="conflicts"):
        JvmSettings(heap_mib=32).heap_arguments(["-XX:MaxHeapSize=256m"])


def test_limited_jvm_failure_keeps_console_without_recording_a_verdict(tmp_path: Path, offline: Mock) -> None:
    result = subprocess.CompletedProcess([], 3, "Terminating due to java.lang.OutOfMemoryError: Java heap space", "")
    with patch.object(subprocess, "run", return_value=result), pytest.raises(RuntimeError, match="heap limit"):
        cli.main([*_args(tmp_path), "--test-heap-mib", "32"])
    rec = Recording(tmp_path / "rec")
    assert not rec.records()
    assert "OutOfMemoryError" in (rec.folder / "testng/generations.Api.a/console.log").read_text()
    assert offline.call_args.args[0] == "rm"


def test_limited_jvm_still_accepts_normal_testng_failure(tmp_path: Path) -> None:
    project = MavenProject(tmp_path / "src", tmp_path / "copy")
    _prepare(project)
    runner = JvmRunner(project, tmp_path / "out", settings=JvmSettings(heap_mib=128))

    def fail(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        report = Path(command[command.index("-d") + 1]) / "testng-results.xml"
        _result(command)
        report.write_text(report.read_text().replace("PASS", "FAIL"))
        return subprocess.CompletedProcess(command, 3, "", "")

    with patch.object(subprocess, "run", side_effect=fail):
        assert runner.run(JavaTest("generations.Api", "a")).outcome == Outcome.FAILED


@pytest.mark.parametrize(
    "old,new",
    [
        ({"database_mib": 512}, {}),
        ({"app_mib": 512}, {"app_mib": 768}),
        ({}, {"test_heap_mib": 128}),
    ],
)
def test_direct_resume_checks_memory_both_ways(tmp_path: Path, old: dict[str, int], new: dict[str, int]) -> None:
    recording = Recording(tmp_path)
    recording.write_meta({"memory_limits": old} if old else {})
    with pytest.raises(ValueError, match="memory_limits"):
        recording.check_resume({"memory_limits": new} if new else {}, [])
    recording.check_resume(recording.meta(), [])
