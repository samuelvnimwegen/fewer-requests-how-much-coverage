import json
import shlex
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fake_runner import FAKE_RUNNER

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.suite.watch import Watch


def test_bad_marks_and_interrupted_join_leave_no_current_suite(tmp_path: Path) -> None:
    command = ["join", "--run", str(tmp_path)]
    marks = tmp_path / "marks.jsonl"
    suite = tmp_path / "suite.jsonl"
    mark = '{"test":"a","outcome":"passed","start_ns":1,"end_ns":2}\n'
    marks.write_text(mark)
    (tmp_path / "exchanges.jsonl").write_text('{"ns":2,"method":"GET","status":200,"target":"/a"}\n')
    cli.main(command)
    assert suite.exists()
    marks.write_text("{}\n")
    with pytest.raises(SystemExit):
        cli.main(command)
    assert not suite.exists()
    marks.write_text(mark)
    with (
        patch("lesstests.suite.watch.shutil.copyfileobj", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        cli.main(command)
    assert not suite.exists()
    cli.main(command)
    assert len(suite.read_text().splitlines()) == 2


def test_failed_repair_keeps_old_runs_out_of_current_results(tmp_path: Path) -> None:
    script = tmp_path / "fake_runner.py"
    script.write_text(FAKE_RUNNER)
    order = tmp_path / "order.txt"
    order.write_text("t.py::last\n")
    out = tmp_path / "checked"
    args = ["repair", "--order", str(order), "--kept", str(order), "--out", str(out), "--run"]
    cli.main([*args, f"{shlex.join([sys.executable, str(script)])} {{file}} {{report}}"])
    assert json.loads((out / "repair.json").read_text())["green"]
    notes = out / "runs" / "notes.txt"
    notes.write_text("manual")
    with pytest.raises(SystemExit, match="usable report"):
        cli.main([*args, "exit 1", "--repeats", "1"])
    assert not (out / "repair.json").exists()
    assert not (out / "repaired.txt").exists()
    assert not (out / "runs/run-002").exists()
    assert notes.read_text() == "manual"
    assert len(list(out.glob("previous-*/runs/run-*/report.xml"))) == 2


@pytest.mark.parametrize("filename", ["marks.jsonl", "exchanges.jsonl", "suite.jsonl", "empty"])
def test_cut_recordings_say_how_to_retry(tmp_path: Path, filename: str, capsys: pytest.CaptureFixture[str]) -> None:
    marks = tmp_path / "marks.jsonl"
    marks.write_text('{"test":"t","outcome":"passed","start_ns":1,"end_ns":2}\n')
    (tmp_path / "exchanges.jsonl").write_text('{"ns":2,"method":"GET","status":200,"target":"/a"}\n')
    if filename in ("empty", "suite.jsonl"):
        suite = tmp_path / "suite.jsonl"
        suite.write_text("" if filename == "empty" else '{"tests":[')
        command = ["reduce", "--recording", str(suite), "--out", str(tmp_path / "pick")]
    else:
        (tmp_path / filename).write_text('{"target":"')
        command = ["join", "--run", str(tmp_path)]
    with pytest.raises(SystemExit) as stopped:
        cli.main(command)
    assert stopped.value.code == 2
    assert "Record again in a fresh folder" in capsys.readouterr().err


def test_repair_interrupt_gives_a_next_step(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    order = tmp_path / "order.txt"
    order.write_text("test.py::test_a\n")
    with (
        patch("lesstests.repair.suite_repair.AloneStudy.repair", side_effect=KeyboardInterrupt),
        pytest.raises(SystemExit) as stopped,
    ):
        cli.main(
            [
                "repair",
                "--order",
                str(order),
                "--kept",
                str(order),
                "--out",
                str(tmp_path / "checked"),
                "--run",
                "pytest {tests} --junitxml {report}",
            ]
        )
    assert stopped.value.code == 130
    assert "Run repair again" in capsys.readouterr().err


def test_a_new_watch_moves_the_joined_file_of_the_last_run_aside(tmp_path: Path) -> None:
    (tmp_path / "suite.jsonl").write_text("old run")
    address = Address("127.0.0.1", 0)
    with Watch(address, address, tmp_path):
        assert not (tmp_path / "suite.jsonl").exists()
    assert [path.read_text() for path in tmp_path.glob("previous-*/suite.jsonl")] == ["old run"]


@pytest.mark.parametrize("changed", ["target", "answer_body", "missing", "outcome"])
def test_daily_refuses_a_joined_file_of_another_run(
    tmp_path: Path, changed: str, capsys: pytest.CaptureFixture[str]
) -> None:
    marks = [
        {
            "test": f"test_a.py::test_{n}",
            "start_ns": n * 10,
            "end_ns": n * 10 + 5,
            "outcome": "passed",
            "source": "a" * 64,
        }
        for n in (1, 2)
    ]
    calls = [
        {"ns": n * 10 + 1, "method": "GET", "target": "/pets", "status": 200, "answer_body": "e30="} for n in (1, 2)
    ]

    def record() -> None:
        for name, rows in (("marks", marks), ("exchanges", calls)):
            (tmp_path / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    def daily(name: str) -> None:
        pick = tmp_path / name
        cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(pick)])
        files = ["--kept", str(pick / "cover.txt"), "--out", str(tmp_path / f"{name}.json")]
        cli.main(["daily", "--run", str(tmp_path), "--pick", str(pick), *files])

    record()
    cli.main(["join", "--run", str(tmp_path)])
    daily("first")
    assert (tmp_path / "first.json").exists()
    if changed == "missing":
        calls.pop()
    elif changed == "outcome":
        marks[1]["outcome"] = "failed"
    else:
        calls[1][changed] = {"target": "/pets?new=1", "answer_body": "eyJhIjoxfQ=="}[changed]
    record()
    with pytest.raises(SystemExit):
        daily("second")
    assert "Run join and reduce again" in capsys.readouterr().err
    assert not (tmp_path / "second.json").exists()
