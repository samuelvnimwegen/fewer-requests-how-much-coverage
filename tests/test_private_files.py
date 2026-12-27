import json
import os
import stat
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest
from fake_restcov import FakeRestCov

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.request_breakdown.execution_intervals import ExecutionIntervalFile
from lesstests.subject.java import JavaTest, Outcome

SOURCE = Path(cli.__file__).parent

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Unix permissions")


@pytest.fixture(autouse=True)
def open_umask() -> Generator[None, None, None]:
    before = os.umask(0)
    yield
    os.umask(before)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize("options", [["--budgets", "50", "--draws", "1"], ["--objective", "tests"]])
def test_select_keeps_its_reports_and_request_archives_private(tmp_path: Path, options: list[str]) -> None:
    recording = Recording(tmp_path / "rec")
    spec = tmp_path / "api.json"
    spec.write_text(json.dumps({"paths": {"/pets": {"get": {}}}}))
    recording.write_meta({"spec": str(spec)})
    exchange = Exchange(
        HttpRequest("GET", "/pets", Headers((("Authorization", "sample"),)), Body()),
        HttpResponse(200, "OK", Headers(), Body(b"{}")),
    )
    for name in ("a", "b"):
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1, [exchange]))
    selection = recording.folder / "selection"
    selection.mkdir()
    (selection / "report.md").touch(mode=0o666)
    with patch("lesstests.coverage.restcov.RestCov", return_value=FakeRestCov()):
        for command in (["coverage"], ["select", *options]):
            cli.main([*command, "--recording", str(recording.folder), "--restcov", "fake"])
    archives = list(selection.rglob("*.tar.gz"))
    assert archives
    assert {_mode(path) for path in [*archives, *selection.glob("*.md"), *selection.glob("*.json")]} == {0o600}


def test_hook_frames_replace_an_open_file_privately(tmp_path: Path) -> None:
    frames = ExecutionIntervalFile(tmp_path / "frames.jsonl")
    frames.path.touch(mode=0o666)
    frames.write([])
    assert _mode(frames.path) == 0o600


def test_only_code_copies_are_written_without_the_private_writer() -> None:
    """Requirement: A new report must not become readable by others because its writer forgot the mode."""
    direct = {
        path.relative_to(SOURCE).as_posix()
        for path in SOURCE.rglob("*.py")
        if ".write_text(" in path.read_text(encoding="utf-8")
    }
    # The rest writes changed test sources and jobs in private temporary folders.
    assert direct == {
        "coverage/jacoco.py",
        "faults/run_fault_injection.py",
        "merge/merge_and_plan.py",
        "subject/java.py",
    }
