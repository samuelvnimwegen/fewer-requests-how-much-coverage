import hashlib
import json
import shlex
import sys
from pathlib import Path

import pytest
from fake_runner import FAKE_RUNNER

from lesstests import cli
from lesstests.repair.runner import CommandRunner


def _repair(folder: Path, order: list[str], command: str, *options: str) -> None:
    (folder / "order").write_text("\n".join(order))
    (folder / "kept").write_text("t.py::needs_setup\n")
    cli.main(
        [
            "repair",
            "--order",
            str(folder / "order"),
            "--kept",
            str(folder / "kept"),
            "--out",
            str(folder),
            "--run",
            command,
            *options,
        ]
    )


@pytest.mark.parametrize(("setup", "verdict"), [(False, "NOT green"), (True, "unverified")])
def test_bad_final_verdict_stops_scripts_after_writing_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], setup: bool, verdict: str
) -> None:
    script = tmp_path / "run.py"
    script.write_text(FAKE_RUNNER)
    order = ["t.py::setup"] if setup else []
    order.append("t.py::needs_setup")
    with pytest.raises(SystemExit) as stopped:
        _repair(tmp_path, order, f"{shlex.join([sys.executable, str(script)])} {{file}} {{report}}", "--max-runs", "3")
    assert stopped.value.code == 1
    assert (tmp_path / "repaired.txt").read_text().splitlines() == order
    assert json.loads((tmp_path / "repair.json").read_text())["green"] is False
    output = capsys.readouterr().out
    assert verdict in output
    assert (
        "3 starts, 1 trial run, 2 of 2 tests kept" if setup else "2 starts, 0 trial runs, 1 of 1 tests kept"
    ) in output
    assert "no reduction after repair" in output


def test_too_few_runs_for_the_first_checks_is_refused_at_once(tmp_path: Path) -> None:
    """Requirement: The message names the option that is too low and no run is wasted on it."""
    with pytest.raises(SystemExit, match="--max-runs 1 .* at least 2"):
        _repair(tmp_path, ["t.py::needs_setup"], "echo started", "--max-runs", "1")
    assert not (tmp_path / "runs").exists()


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("echo started && sleep 10", "timed out after 0.25 seconds"),
        ("echo started", "no report"),
        ("echo started # {reports}", "no report"),
        ("echo started && touch {reports}/build.log", "no report"),
    ],
)
def test_stopped_and_missing_reports_explain_the_difference(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str, reason: str
) -> None:
    with pytest.raises(SystemExit, match="usable report"):
        _repair(tmp_path, ["t.py::needs_setup"], command, "--timeout", "0.25", "--repeats", "1")
    log = (tmp_path / "runs/run-001/output.txt").read_text()
    assert log.startswith("started\n")
    for message in (capsys.readouterr().err, log):
        assert reason in message
        assert ("--timeout" in message) == ("sleep" in command)


def test_a_report_folder_with_a_report_is_not_called_empty(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: A broken report is another problem than a runner that wrote none."""
    with pytest.raises(SystemExit, match="usable report"):
        _repair(tmp_path, ["t.py::needs_setup"], "echo '<testsuite>' > {reports}/TEST-a.xml", "--repeats", "1")
    assert "no report" not in capsys.readouterr().err


@pytest.mark.parametrize("mark", ["", "# {file}"])
def test_a_command_that_runs_dropped_tests_too_never_gives_a_green_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mark: str
) -> None:
    """Requirement: The kept test passes only because the whole suite ran, so the check proves nothing about it."""
    script = tmp_path / "run.py"
    script.write_text(FAKE_RUNNER)
    (tmp_path / "all").write_text("t.py::setup\nt.py::needs_setup\n")
    with pytest.raises(SystemExit, match="'t.py::setup'.*not in the list"):
        _repair(
            tmp_path,
            ["t.py::setup", "t.py::needs_setup"],
            f"{shlex.join([sys.executable, str(script), str(tmp_path / 'all')])} {{report}} {mark}",
        )
    assert not (tmp_path / "repaired.txt").exists()
    assert not (tmp_path / "runs/run-002").exists()
    assert "green" not in capsys.readouterr().out


@pytest.mark.parametrize("folder", [".", "run"])
@pytest.mark.parametrize(
    ("ends", "same", "note"), [([5, 6], True, False), ([0, 0], True, True), ([0, 0], False, False)]
)
def test_a_run_longer_than_its_recording_gets_one_note(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    folder: str,
    ends: list[int],
    same: bool,
    note: bool,
) -> None:
    """Requirement: A runner that hangs is named with its output, and a pick of another recording says nothing."""
    monkeypatch.setattr(CommandRunner, "PATIENCE", 0.1)
    recording, pick = tmp_path / folder, tmp_path / "pick"
    recording.mkdir(exist_ok=True)
    pick.mkdir()
    test = "t.py::needs_setup"
    rows = [
        {"test": f"{test}{worker}", "start_ns": 0, "end_ns": end * 10**9, "outcome": "passed", "worker": f"gw{worker}"}
        for worker, end in enumerate(ends)
    ]
    (recording / "marks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    head = {"tests": [test], "outcomes": {test: "passed"}, "unowned": 0, "request_count": 0}
    (recording / "suite.jsonl").write_text(json.dumps(head) + "\n")
    digest = hashlib.sha256((recording / "suite.jsonl").read_bytes() if same else b"").hexdigest()
    (pick / "reduction.json").write_text(json.dumps({"recording_sha256": digest}))
    for name in ("order.txt", "cover.txt"):
        (pick / name).write_text(f"{test}\n")
    lists = ["--order", str(pick / "order.txt"), "--kept", str(pick / "cover.txt"), "--out", str(tmp_path / "out")]
    with pytest.raises(SystemExit):
        cli.main(["repair", *lists, "--run", "sleep 0.5 # {tests} {report}", "--repeats", "1", "--max-runs", "1"])
    errors = capsys.readouterr().err
    assert errors.count("This run already takes longer than the recording (0 s).") == int(note)
    assert ("run-001/output.txt. Stop it with Ctrl+C." in errors) == note
    assert cli.RepairCommand.recorded(pick / "order.txt") == (sum(ends) if same else None)
