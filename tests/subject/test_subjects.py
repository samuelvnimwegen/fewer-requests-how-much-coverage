import json
import os
import socket
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from lesstests.subject.service import DockerService
from lesstests.subject.subjects import RESTFUL_BOOKER, SUBJECTS, VAMPI, LocalSubject, SuiteCatalog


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


BROKEN = {
    # Six VAmPI files use these without importing them.
    "vampi": ("single_agent", "Home.java", "package generations;\nclass Home { Map<A, A> m = new HashMap<>(); }\n"),
    # The Restful Booker classes are named after a file they do not live in.
    "restful-booker": ("single-agent", "Auth.java", "package generations;\npublic class AuthTest {}\n"),
}
FIXED = {
    "vampi": "package generations;\nimport java.util.HashMap;\nimport java.util.Map;\n"
    "class Home { Map<A, A> m = new HashMap<>(); }\n",
    "restful-booker": "package generations;\npublic class Auth {}\n",
}


@pytest.mark.parametrize("subject", [VAMPI, RESTFUL_BOOKER])
def test_the_single_agent_overlay_fixes_the_files_that_do_not_compile_as_shipped(
    tmp_path: Path, subject: LocalSubject
) -> None:
    folder, name, source = BROKEN[subject.name]
    (tmp_path / folder).mkdir()
    (tmp_path / folder / name).write_text(source)
    (overlay,) = subject.overlays(tmp_path, "single-agent")
    overlay.apply(tmp_path / "copy")
    assert (tmp_path / "copy" / "src/test/java/generations" / name).read_text() == FIXED[subject.name]


def test_vampi_keeps_its_database_in_tmpfs_so_a_restart_wipes_it() -> None:
    arguments = VAMPI.container.run_arguments("lt", "127.0.0.1:5002:5000")
    assert arguments[arguments.index("--tmpfs") + 1] == "/vampi/database"
    assert arguments[-1].startswith("erev0s/vampi@sha256:")


def test_only_vampi_asks_record_to_redo_a_skipped_test() -> None:
    # VAmPI's `/createdb` fails by chance, and the test it set up comes back skipped.
    assert VAMPI.redo_skipped > 0
    assert [name for name, subject in SUBJECTS.items() if subject.redo_skipped] == ["vampi"]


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


def _create_db(base: str) -> int:
    # `/createdb` fails about 1 time in 25 when two random book titles collide.
    status = 0
    for _ in range(4):
        status = _call(f"{base}/createdb")[0]
        if status == 200:
            break
    return status


LIVE = pytest.mark.skipif(os.environ.get("LESSTESTS_LIVE") != "1", reason="needs Docker and the subject's image")


@pytest.mark.live
@LIVE
def test_a_vampi_reset_forgets_a_registered_user() -> None:
    service = DockerService(VAMPI.container, _free_port(), "lesstests-live-vampi")
    base = f"http://{service.address.host}:{service.address.port}"
    service.start()
    try:
        assert _create_db(base) == 200
        user = {"username": "live", "password": "pw", "email": "live@example.com"}
        assert _call(f"{base}/users/v1/register", user)[0] == 200
        assert _call(f"{base}/users/v1/live")[0] == 200
        service.reset()

        # The tables are gone until the next `/createdb`.
        assert _call(f"{base}/users/v1/live")[0] == 500
        assert _create_db(base) == 200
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
