import json
import os
import subprocess
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.control import Control
from lesstests.suite.rust import RustTests
from lesstests.suite.watch import SuiteJoin


def _output(name: str, status: str, counts: tuple[int, int, int]) -> str:
    passed, failed, ignored = counts
    return (
        f"\nrunning 1 test\ntest {name} ... {status}\n\n"
        f"test result: {'FAILED' if failed else 'ok'}. {passed} passed; {failed} failed; "
        f"{ignored} ignored; 0 measured; 2 filtered out; finished in 0.00s\n\n"
    )


GOOD = _output("nested::one", "ok", (1, 0, 0))
BAD = _output("two", "FAILED", (0, 1, 0)).replace("\ntest result:", "\nfailures:\n    two\ntest result:")
SKIP = _output("three", "ignored, optional", (0, 0, 1))
LIST = "nested::one: test\ntwo: test\nthree: test\n"


@pytest.mark.parametrize(
    ("name", "text", "code"),
    [
        ("other", GOOD, 0),
        ("nested::one", GOOD, 101),
        ("nested::one", GOOD.replace("1 passed", "0 passed"), 0),
        ("nested::one", GOOD.replace("1 test", "2 tests"), 0),
        ("nested::one", GOOD.replace("ok.", "FAILED."), 0),
        ("two", BAD, 0),
        ("two", BAD, -9),
        ("two", BAD.partition("failures:")[0], 101),
        ("three", SKIP.replace("ignored, optional", "ok"), 0),
        ("three", "", 0),
    ],
)
def test_rust_needs_a_complete_matching_result(name: str, text: str, code: int) -> None:
    with pytest.raises(ValueError, match="did not finish"):
        RustTests.outcome(name, text, code)


def test_expected_panic_counts_as_a_pass() -> None:
    assert RustTests.outcome("panic", _output("panic - should panic", "ok", (1, 0, 0)), 0) == "passed"


def _fake_cargo(monkeypatch: pytest.MonkeyPatch, listing: str = LIST, *, crash: bool = False) -> list[str]:
    started: list[str] = []

    def run(command: list[str | Path], *, stdout: int, check: bool) -> subprocess.CompletedProcess[bytes]:
        assert stdout == subprocess.PIPE and not check
        if command[0] == "cargo":
            assert command[1:] == ["test", "--test", "api", "--no-run", "--message-format=json-render-diagnostics"]
            artifact = {
                "reason": "compiler-artifact",
                "target": {"kind": ["test"], "name": "api"},
                "executable": "/api",
            }
            return subprocess.CompletedProcess(command, 0, json.dumps(artifact).encode())
        assert command[0] == Path("/api")
        if command[1] == "--list":
            return subprocess.CompletedProcess(command, 0, listing.encode())
        name = str(command[3])
        assert command[1:] == ["--test-threads=1", "--exact", name, "--format", "pretty", "--color", "never"]
        started.append(name)
        code, text = {"nested::one": (0, GOOD), "two": (101, BAD), "three": (0, SKIP)}[name]
        return subprocess.CompletedProcess(command, code, b"" if crash else text.encode())

    monkeypatch.setattr(subprocess, "run", run)
    return started


def test_rust_marks_each_process_and_reruns_only_the_pick_in_file_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = _fake_cargo(monkeypatch)
    tests = RustTests.build("api")
    control = Control(tmp_path / "marks", 0)
    control.start()
    try:
        assert not tests.run(control.port, None, None)
    finally:
        control.stop()
    assert started == ["nested::one", "two", "three"]
    marks = SuiteJoin.read(control.path).marks
    assert [(mark.test, mark.outcome) for mark in marks] == [
        ("rust.api#nested::one", "passed"),
        ("rust.api#two", "failed"),
        ("rust.api#three", "skipped"),
    ]
    assert marks[0].end_ns < marks[1].start_ns < marks[1].end_ns < marks[2].start_ns
    started.clear()
    ids = ["rust.api#three", "rust.api#nested::one"]
    path = tmp_path / "pick.xml"
    assert tests.run(None, ids, path)
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    assert started == ["three", "nested::one"]
    assert JUnitReport(path).red(ids, JUnitIds()) == {ids[0]}
    assert not tests.run(None, ["rust.api#two"], path)
    assert JUnitReport(path).red(["rust.api#two"], JUnitIds()) == {"rust.api#two"}


@pytest.mark.parametrize("listing", ["", "one: benchmark", "one: test\none: test", "bad", "-x: test"])
def test_rust_rejects_bad_listings(monkeypatch: pytest.MonkeyPatch, listing: str) -> None:
    started = _fake_cargo(monkeypatch, listing)
    with pytest.raises(ValueError):
        RustTests.build("api").discover()
    assert not started


@pytest.mark.parametrize("ids", [[], ["rust.api#two"] * 2, ["rust.other#two"], ["rust.api#nested"]])
def test_rust_rejects_wrong_picks_before_starting_any_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ids: list[str]
) -> None:
    started = _fake_cargo(monkeypatch)
    with pytest.raises(ValueError):
        RustTests.build("api").run(None, ids, tmp_path / "report")
    assert not started
    assert not (tmp_path / "report").exists()


def test_rust_crash_leaves_no_usable_marks_or_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_cargo(monkeypatch, crash=True)
    tests = RustTests.build("api")
    control = Control(tmp_path / "marks", 0)
    control.start()
    try:
        with pytest.raises(ValueError, match="did not finish"):
            tests.run(control.port, None, None)
    finally:
        with pytest.raises(ValueError, match="no end mark"):
            control.stop()
    with pytest.raises(ValueError, match="no end mark"):
        SuiteJoin.read(control.path)
    with pytest.raises(ValueError, match="did not finish"):
        tests.run(None, ["rust.api#two"], tmp_path / "report")
    assert not (tmp_path / "report").exists()


def test_rust_interrupted_between_processes_refuses_the_completed_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_cargo(monkeypatch)
    tests = RustTests.build("api")
    control = Control(tmp_path / "marks", 0)

    def send(port: int, event: str, test: str) -> None:
        Control.send(port, event, test)
        if event == "passed":
            raise KeyboardInterrupt

    monkeypatch.setattr(RustTests, "mark", staticmethod(send))
    control.start()
    try:
        with pytest.raises(KeyboardInterrupt):
            tests.run(control.port, None, None)
    finally:
        with pytest.raises(ValueError, match="Record the full suite again"):
            control.stop()
    with pytest.raises(ValueError, match="Record the full suite again"):
        SuiteJoin.read(control.path)
