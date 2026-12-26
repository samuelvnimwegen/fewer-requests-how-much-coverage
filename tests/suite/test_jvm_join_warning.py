import json
from pathlib import Path

import pytest

from lesstests import cli


@pytest.mark.parametrize("jvm", [True, False])
def test_join_warns_that_the_build_can_stop_between_jvm_plans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], jvm: bool
) -> None:
    """A complete first plan alone cannot prove that the build ran the next one."""
    if jvm:
        (tmp_path / "lesstests.jar").touch()
    mark = {"test": "PeopleTests#list", "start_ns": 10, "end_ns": 20, "outcome": "passed"}
    call = {"ns": 15, "method": "GET", "target": "/people", "status": 200, "request_body": "", "answer_body": ""}
    (tmp_path / "marks.jsonl").write_text(json.dumps(mark) + "\n")
    (tmp_path / "exchanges.jsonl").write_text(json.dumps(call) + "\n")

    cli.main(["join", "--run", str(tmp_path)])

    output = capsys.readouterr()
    assert "1 tests (1 passed)" in output.out
    assert (tmp_path / "suite.jsonl").is_file()
    assert ("between JVM test plans" in output.err) is jvm
