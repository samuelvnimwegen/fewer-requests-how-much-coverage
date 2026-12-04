from dataclasses import replace
from pathlib import Path

import pytest

from lesstests.coverage.jacoco import AgentCoverage, JaCoCo
from lesstests.subject.lane import Lane
from lesstests.subject.service import DatabaseService, DockerService
from lesstests.subject.subjects import FINERACT, GOOGLE_DRIVE, PETSTORE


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


def test_live_subject_moves_only_local_proxy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LESSTESTS_LANE", "1")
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
