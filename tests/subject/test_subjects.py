import json
import os
import socket
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.record.recording import Recording
from lesstests.subject import subjects
from lesstests.subject.java import MavenProject
from lesstests.subject.service import DockerService
from lesstests.subject.subjects import RESTFUL_BOOKER, SUBJECTS, VAMPI, LocalSubject, SuiteCatalog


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

    def __init__(self, suite: Any, runner: Any, service: Any, proxy: Any, recording: Recording, *rest: Any) -> None:
        self.suite = suite
        self.service = service
        self.proxy = proxy
        self.meta: dict[str, Any] = {}
        FakeRecorder.made.append(self)

    def run(self, meta: dict[str, Any], progress: Any = None, tests: list[Any] | None = None) -> None:
        self.meta = meta


def test_vampi_and_restful_booker_are_subjects_with_both_besjes_suites() -> None:
    assert {"vampi", "restful-booker"} <= set(SUBJECTS)
    for subject in (VAMPI, RESTFUL_BOOKER):
        assert set(subject.suites) == {"single-agent", "multi-agent"}
        assert SuiteCatalog.source(subject, "multi-agent").package == "generations"
        assert subject.server_code is None


@pytest.mark.parametrize(
    ("subject", "folder", "listen", "port"),
    [(VAMPI, "single_agent", 5001, 5002), (RESTFUL_BOOKER, "single-agent", 3001, 3002)],
)
def test_the_single_agent_suite_replaces_the_generations_package(
    tmp_path: Path, subject: LocalSubject, folder: str, listen: int, port: int
) -> None:
    overlays = subject.overlays(tmp_path, "single-agent")
    assert [(overlay.source, overlay.target) for overlay in overlays] == [
        (tmp_path / folder, "src/test/java/generations")
    ]
    assert subject.overlays(tmp_path, "multi-agent") == ()

    # The tests call a fixed address, so the proxy has to take that port.
    assert (subject.listen.host, subject.listen.port) == ("127.0.0.1", listen)
    assert subject.service_port == port


def test_vampi_keeps_its_database_in_tmpfs_so_a_restart_wipes_it() -> None:
    arguments = VAMPI.container.run_arguments("lt", "127.0.0.1:5002:5000")
    assert arguments[arguments.index("--tmpfs") + 1] == "/vampi/database"
    assert arguments[-1].startswith("erev0s/vampi@sha256:")


@pytest.mark.parametrize("name", ["vampi", "restful-booker"])
def test_record_wires_the_new_subjects_like_petstore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr(subjects, "MavenProject", FakeMaven)
    monkeypatch.setattr(cli, "Recorder", FakeRecorder)
    FakeRecorder.made.clear()
    project = tmp_path / name
    args = ["record", "--subject", name, "--project", str(project), "--suite", "single-agent"]
    cli.main([*args, "--out", str(tmp_path / "rec")])

    recorder = FakeRecorder.made[0]
    assert recorder.suite.package == "generations"
    subject = SUBJECTS[name]
    assert isinstance(subject, LocalSubject)
    assert recorder.service.address.port == subject.service_port
    assert recorder.meta["subject"] == name
    assert recorder.meta["spec"] == str(project.resolve() / "specification.json")
    assert recorder.meta["image"].split("@")[1].startswith("sha256:")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _call(url: str, body: Mapping[str, object] | None = None) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body).encode()
    # Restful Booker answers 418 to a request without an Accept header.
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, None


LIVE = pytest.mark.skipif(os.environ.get("LESSTESTS_LIVE") != "1", reason="needs Docker and the subject's image")


@pytest.mark.live
@LIVE
def test_a_vampi_reset_forgets_a_registered_user() -> None:
    service = DockerService(VAMPI.container, _free_port(), "lesstests-live-vampi")
    base = f"http://{service.address.host}:{service.address.port}"
    service.start()
    try:
        assert _call(f"{base}/createdb")[0] == 200
        user = {"username": "live", "password": "pw", "email": "live@example.com"}
        assert _call(f"{base}/users/v1/register", user)[0] == 200
        assert _call(f"{base}/users/v1/live")[0] == 200
        service.reset()

        # The tables are gone until the next `/createdb`.
        assert _call(f"{base}/users/v1/live")[0] == 500
        assert _call(f"{base}/createdb")[0] == 200
        assert _call(f"{base}/users/v1/live")[0] == 404
    finally:
        service.stop()


@pytest.mark.live
@LIVE
def test_a_restful_booker_reset_forgets_a_new_booking() -> None:
    service = DockerService(RESTFUL_BOOKER.container, _free_port(), "lesstests-live-booker")
    base = f"http://{service.address.host}:{service.address.port}"
    service.start()
    try:
        dates = {"checkin": "2026-12-01", "checkout": "2026-12-02"}
        booking = {"firstname": "Live", "lastname": "Test", "totalprice": 1, "depositpaid": True, "bookingdates": dates}
        status, created = _call(f"{base}/booking", booking)
        assert status == 200
        assert _call(f"{base}/booking/{created['bookingid']}")[0] == 200
        service.reset()
        assert _call(f"{base}/booking/{created['bookingid']}")[0] == 404
    finally:
        service.stop()
