import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.policies import AfterWrites
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import ResetTime
from lesstests.record.recording_storage import Recording
from lesstests.rerun import run
from lesstests.rerun.order import RunOrder
from lesstests.rerun.run import PolicyRun, ToolCommit
from lesstests.subject.java import JavaTest, JUnitLauncher, Outcome
from lesstests.subject.subjects import SUBJECTS


def _source(folder: Path) -> Recording:
    recording = Recording(folder)
    for name in "abc":
        recording.save(RecordedTest(JavaTest("s.Api", name), Outcome.PASSED, 1.0))
    meta = {"subject": "petstore", "suite": "single-agent", "package": "s", "spec": "x.json", "code_coverage": True}
    recording.write_meta({**meta, "image": "petstore-local:1", "tests": 3, "started": "then"})
    return recording


class FakeRecorder:
    made: list["FakeRecorder"] = []

    def __init__(self, suite: Any, runner: Any, service: Any, proxy: Any, recording: Recording, reset: Any) -> None:
        self.runner = runner
        self.recording = recording
        self.reset = reset
        self.resets: list[ResetTime] = []
        self.repeats: list[RecordedTest] = []
        FakeRecorder.made.append(self)

    def run(self, meta: dict[str, Any], progress: Any = None, tests: list[JavaTest] | None = None) -> None:
        self.meta = meta
        self.recording.write_meta(meta)
        for number, test in enumerate(tests or []):
            self.recording.save(RecordedTest(test, Outcome.PASSED, 1.5 + number))
        self.resets.append(ResetTime(tests[0] if tests else JavaTest("s.Api", "a"), 2.25))
        if tests:
            first = Exchange(HttpRequest("GET", "/p", Headers(), Body()), HttpResponse(500, "", Headers(), Body()))
            self.repeats.append(RecordedTest(tests[-1], Outcome.FAILED, 0.75, [first]))


def test_a_run_keeps_the_order_and_writes_its_resets_and_times(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "Recorder", FakeRecorder)
    monkeypatch.setattr(ToolCommit, "of", classmethod(lambda cls: "abc123"))
    FakeRecorder.made.clear()
    source = _source(tmp_path / "rec")
    order = RunOrder((JavaTest("s.Api", "c"), JavaTest("s.Api", "a")))
    log = PolicyRun(source, Recording(tmp_path / "w"), "after-writes").run(order, {})

    recorder = FakeRecorder.made[0]
    assert isinstance(recorder.reset, AfterWrites)
    assert recorder.meta["tool_commit"] == "abc123"
    assert recorder.meta["policy"] == "after-writes"
    assert recorder.meta["copy"] == str(source.project_folder)
    assert "code_coverage" not in recorder.meta
    assert recorder.meta["image"] == SUBJECTS["petstore"].meta()["image"] != "petstore-local:1"
    saved = json.loads((tmp_path / "w" / "run.json").read_text())
    assert saved["resets"] == 1
    assert saved["reset_seconds"] == [{"before": "s.Api.c", "seconds": 2.25}]
    assert saved["test_seconds"] == [{"test": "s.Api.c", "seconds": 1.5}, {"test": "s.Api.a", "seconds": 2.5}]
    assert saved["repeated"] == [{"test": "s.Api.a", "first_outcome": "failed", "seconds": 0.75, "requests": 1}]
    assert (tmp_path / "w" / "order.txt").read_text() == "s.Api.c\ns.Api.a\n"
    assert log.seconds >= 0


def test_a_folder_that_holds_a_run_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "Recorder", FakeRecorder)
    out = Recording(tmp_path / "w")
    out.write_meta({"policy": "once"})
    with pytest.raises(ValueError, match="already holds a run"):
        PolicyRun(_source(tmp_path / "rec"), out, "once").run(RunOrder(()), {})


def test_the_tool_commit_comes_from_git_and_says_so_plainly_without_a_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    git = ["git", "-C", str(checkout), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (checkout / "run.py").write_text("", encoding="utf-8")
    (checkout / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    subprocess.run([*git, "add", "run.py", ".gitignore"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "first"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    assert ToolCommit.of(checkout) == head

    # A tool installed into the ignored environment of another project must not take that project's commit.
    installed = checkout / ".venv" / "lib" / "site-packages" / "lesstests" / "rerun"
    installed.mkdir(parents=True)
    (installed / "run.py").write_text("", encoding="utf-8")
    assert ToolCommit.of(installed) == ToolCommit.UNKNOWN

    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    assert ToolCommit.of(plain) == ToolCommit.UNKNOWN
    monkeypatch.setenv("PATH", str(plain))
    assert ToolCommit.of(checkout) == ToolCommit.UNKNOWN


def test_rerun_uses_the_evomaster_toolchain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "Recorder", FakeRecorder)
    source = _source(tmp_path / "rec")
    source.write_meta({**source.meta(), "suite": "evomaster", "package": "evomaster.petstore"})
    out = tmp_path / "rerun"
    cli.main(["rerun", "--recording", str(source.folder), "--out", str(out)])
    assert isinstance(FakeRecorder.made[-1].runner._launcher, JUnitLauncher)
    assert Recording(out).meta()["suite"] == "evomaster"
