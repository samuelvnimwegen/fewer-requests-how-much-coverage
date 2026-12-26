import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fake_runner import FAKE_RUNNER

from lesstests import cli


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
    cli.main([*args, f"{sys.executable} {script} {{file}} {{report}}"])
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
