from dataclasses import replace
from pathlib import Path

import pytest

from lesstests.coverage.jacoco import AgentCoverage, JaCoCo
from lesstests.record.proxy import RecordingProxy
from lesstests.record.tls import CertificateAuthority
from lesstests.subject.java import JvmSettings, MavenProject
from lesstests.subject.lane import Lane
from lesstests.subject.service import DatabaseService, DockerService
from lesstests.subject.subjects import FINERACT, GOOGLE_DRIVE, PETSTORE, Runners, SuiteCatalog


@pytest.mark.parametrize("number", [0, 1, 2])
def test_fineract_resources_and_client_move_together(number: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", str(number))
    connection = FINERACT.connect({}, JaCoCo(Path("/lib")))
    suffix = f"-lane{number}" if number else ""
    offset = 100 * number
    service = connection.service
    assert isinstance(service, DatabaseService)
    assert service._name == f"lesstests-fineract{suffix}"
    assert service._db == f"lesstests-fineract-db{suffix}"
    assert service.address.port == 8092 + offset
    assert service._app.port == 8080
    assert connection.proxy._listen.port == 8091 + offset
    assert connection.settings.public_env["BACKEND_PORT"] == str(8091 + offset)
    assert f"127.0.0.1:{8093 + offset}:6300" in service._app.docker_args
    assert isinstance(connection.code, AgentCoverage)
    assert connection.code.code.port == 8093 + offset


def test_petstore_moves_fixed_port_client_to_lane_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", "2")
    connection = PETSTORE.connect({})
    assert isinstance(connection.service, DockerService)
    assert connection.service._name == "lesstests-petstore-lane2"
    assert connection.service.address.port == 8282
    assert connection.proxy._listen.port == 8281
    assert connection.settings.properties["lesstests.proxy.port"] == "8281"
    assert connection.settings.listeners
    assert isinstance(connection.proxy, RecordingProxy)


def test_petstore_default_lane_needs_no_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LESSTESTS_LANE", raising=False)
    connection = PETSTORE.connect({})
    assert isinstance(connection.service, DockerService)
    assert connection.service._name == "lesstests-petstore"
    assert connection.service.address.port == 8082
    assert connection.proxy._listen.port == 8081
    assert isinstance(connection.proxy, RecordingProxy)
    assert not connection.settings.properties
    assert not connection.settings.listeners


@pytest.mark.parametrize(("number", "compiled"), [("0", 0), ("2", 1)])
def test_listener_is_compiled_only_in_a_lane(
    number: str, compiled: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", number)
    calls: list[Path] = []

    def compile_listener(_project: MavenProject, output: Path) -> Path:
        calls.append(output)
        return output / "listener-classes"

    monkeypatch.setattr(MavenProject, "compile_listener", compile_listener)
    project = MavenProject(tmp_path / "source", tmp_path / "work", ())
    runner = Runners.of(PETSTORE, project, tmp_path / "reports", JvmSettings())
    assert len(calls) == compiled
    assert len(runner._settings.classpath) == compiled


def test_listener_classpath_keeps_the_shared_properties(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", "1")
    monkeypatch.setattr(MavenProject, "compile_listener", lambda _project, output: output)
    settings = JvmSettings()
    runner = Runners.of(PETSTORE, MavenProject(tmp_path / "source", tmp_path / "work", ()), tmp_path, settings)
    settings.properties["lesstests.execution"] = "token"
    assert "-Dlesstests.execution=token" in runner._settings.java_arguments()


def test_env_file_cannot_send_a_lane_to_another_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", "1")
    with pytest.raises(ValueError, match="BACKEND_PORT"):
        FINERACT.connect({"BACKEND_PORT": "8091"})
    environment = FINERACT.connect({"BACKEND_PORT": "8191"}).settings.environment()
    assert environment is not None
    assert environment["BACKEND_PORT"] == "8191"


def test_live_subject_moves_only_local_proxy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", "1")
    monkeypatch.setattr(CertificateAuthority, "java_truststore", lambda self, path, password: path)
    subject = replace(GOOGLE_DRIVE, ca_folder=tmp_path / "ca")
    connection = subject.connect(dict.fromkeys(subject.required_env, "dummy"))
    assert connection.settings.properties["lesstests.proxy.port"] == "8189"
    assert connection.service.address.port == 443


@pytest.mark.parametrize("invalid", ["-1", "", "1.5", "x", "600"])
def test_invalid_lane_rejected_before_start(monkeypatch: pytest.MonkeyPatch, invalid: str) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", invalid)
    with pytest.raises(ValueError, match="LESSTESTS_LANE"):
        FINERACT.connect({})


def test_default_lane_keeps_original_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LESSTESTS_LANE", raising=False)
    assert Lane.current().port(8092) == 8092
    assert Lane.current().name("lesstests-fineract") == "lesstests-fineract"


def test_evomaster_refuses_a_lane_that_needs_the_testng_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", "1")
    with pytest.raises(ValueError, match="LESSTESTS_LANE=0"):
        SuiteCatalog.subject("petstore", "evomaster").connect({})
