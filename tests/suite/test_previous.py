from pathlib import Path
from unittest.mock import patch

import pytest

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


def test_a_new_watch_moves_the_joined_file_of_the_last_run_aside(tmp_path: Path) -> None:
    (tmp_path / "suite.jsonl").write_text("old run")
    address = Address("127.0.0.1", 0)
    with Watch(address, address, tmp_path):
        assert not (tmp_path / "suite.jsonl").exists()
    assert [path.read_text() for path in tmp_path.glob("previous-*/suite.jsonl")] == ["old run"]
