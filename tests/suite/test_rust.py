import json
import os
import subprocess
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.control import Control
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.rust import RustTests, main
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


def _fake_cargo(
    monkeypatch: pytest.MonkeyPatch, listing: str = LIST, *, crash: bool = False, calls: dict[str, str] | None = None
) -> list[str]:
    started: list[str] = []

    def run(
        command: list[str | Path], *, stdout: int, check: bool, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[bytes]:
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
        assert env is not None and ("LESSTESTS_RUST_RECORD" in env) == (calls is not None)
        if calls and name in calls:
            Path(env["LESSTESTS_RUST_RECORD"]).write_text(calls[name])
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


def test_calls_without_a_port_belong_to_the_test_of_their_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = "POST\t/pets?x=1\t546f6d\t201\t7b7d\n"
    monkeypatch.setenv("LESSTESTS_RUST_RECORD", "old")
    calls = {"nested::one": sent + "GET\t/pets\t\t200\t\n", "two": "GET\t/panic\t\t0\t\n"}
    started = _fake_cargo(monkeypatch, calls=calls)
    path = tmp_path / "run" / "suite.jsonl"
    tests = RustTests.build("api")
    assert not tests.record(path)
    assert started == ["nested::one", "two", "three"]
    recording = SuiteRecording.load(path)
    assert recording.outcomes == {
        "rust.api#nested::one": "passed",
        "rust.api#two": "failed",
        "rust.api#three": "skipped",
    }
    assert recording.unanswered == 1
    assert [(c.test, c.method, c.target, c.request_body, c.status, c.answer_body) for c in recording.calls] == [
        ("rust.api#nested::one", "POST", "/pets?x=1", b"Tom", 201, b"{}"),
        ("rust.api#nested::one", "GET", "/pets", b"", 200, b""),
        ("rust.api#two", "GET", "/panic", b"", None, b""),
    ]
    with pytest.raises(FileExistsError):
        tests.record(path)


def test_a_repair_run_never_records(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LESSTESTS_RUST_RECORD", "old")
    _fake_cargo(monkeypatch)
    assert RustTests.build("api").run(None, ["rust.api#nested::one"], tmp_path / "report.xml")


def test_a_recording_without_the_layer_names_the_next_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_cargo(monkeypatch, calls={})
    with pytest.raises(ValueError, match="--install"):
        RustTests.build("api").record(tmp_path / "suite.jsonl")
    assert not (tmp_path / "suite.jsonl").exists()


@pytest.mark.parametrize(
    ("kind", "target", "option", "name"),
    [("bin", "server", ["--bin", "server"], "server"), ("lib", None, ["--lib"], "pets")],
)
def test_unit_tests_of_a_binary_or_library_can_be_chosen(
    monkeypatch: pytest.MonkeyPatch, kind: str, target: str | None, option: list[str], name: str
) -> None:
    """Requirement: Rust tests often stand next to the code. The normal program itself is not a test binary."""

    def run(command: list[str], *, stdout: int, check: bool) -> subprocess.CompletedProcess[bytes]:
        assert command[:-2] == ["cargo", "test", *option] and stdout == subprocess.PIPE and not check
        rows = [
            {
                "reason": "compiler-artifact",
                "target": {"kind": [kind], "name": name},
                "profile": {"test": test},
                "executable": path,
            }
            for test, path in ((False, "/program"), (True, "/tests"))
        ]
        return subprocess.CompletedProcess(command, 0, "\n".join(map(json.dumps, rows)).encode())

    monkeypatch.setattr(subprocess, "run", run)
    assert RustTests.build(target, kind) == RustTests(name, Path("/tests"))


@pytest.mark.parametrize(("option", "framework"), [([], "axum"), (["--actix"], "actix_web")])
def test_the_layer_is_copied_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: list[str],
    framework: str,
) -> None:
    target = tmp_path / "lesstests.rs"
    monkeypatch.setattr("sys.argv", ["rust", "--install", str(target), *option])
    main()
    source = target.read_text()
    assert f"use {framework}::" in source and "pub async fn record" in source and "impl Drop for Row" in source
    with pytest.raises(SystemExit):
        main()
    assert "File exists" in capsys.readouterr().err
    assert target.read_text() == source


def test_actix_is_only_a_choice_for_install(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["rust", "--lib", "--record", "suite.jsonl", "--actix"])
    with pytest.raises(SystemExit):
        main()
    assert "Use --actix with --install." in capsys.readouterr().err


@pytest.mark.parametrize(
    ("quiet", "notice"),
    [
        (0, ""),
        (1, "1 passing test with no recorded request.\n"),
        (2, "2 passing tests with no recorded request.\n"),
    ],
)
def test_a_recording_counts_the_passing_tests_without_a_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], quiet: int, notice: str
) -> None:
    """Requirement: An app without the layer loses its requests. This count is the only sign of it."""
    names = ["one", "two", "three"]
    outcomes = {f"rust.api#{name}": "passed" for name in names} | {"rust.api#red": "failed", "rust.api#off": "skipped"}
    tests = RustTests("api", Path("/api"))

    def one(name: str, log: Path | None = None) -> str:
        if log and name in names[quiet:]:
            log.write_text("GET\t/pets\t\t0\t\n")
        return outcomes[f"rust.api#{name}"]

    monkeypatch.setattr(RustTests, "discover", lambda _: {test: test.removeprefix("rust.api#") for test in outcomes})
    monkeypatch.setattr(RustTests, "_one", staticmethod(one))
    tests.record(tmp_path / "suite.jsonl")
    output = capsys.readouterr().out
    assert output.endswith(notice)
    assert ("no recorded request" in output) == bool(notice)
