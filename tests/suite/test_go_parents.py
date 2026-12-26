import json
import subprocess
from pathlib import Path
from typing import TextIO

import pytest

from lesstests.suite.go import GoTests


def _events(position: str) -> list[str]:
    parent = "TestPets/error"
    leaf = parent + "/notFound"
    sibling = [(parent, "run"), (parent, "pass")]
    child = [(leaf, "run"), (leaf, "pass")]
    middle = {"before": sibling + child, "after": child + sibling, "around": [sibling[0], *child, sibling[1]]}
    rows = [("TestPets", "run"), *middle[position], ("TestPets", "pass"), ("", "pass")]
    return [json.dumps({"Test": test, "Action": action}) for test, action in rows]


@pytest.mark.parametrize("position", ["before", "after", "around"])
def test_a_slash_in_a_go_name_does_not_hide_an_unmarked_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, position: str
) -> None:
    name = "go#TestPets/error/notFound"
    events = _events(position)

    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        call = {"test": name, "method": "GET", "target": "/pets", "status": 404}
        Path(env["LESSTESTS_GO_RECORD"]).write_text(json.dumps({"start": name}) + "\n" + json.dumps(call) + "\n")
        stdout.write("\n".join(events))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    recording = tmp_path / "suite.jsonl"
    report = tmp_path / "report.xml"
    if position == "around":
        GoTests.record(recording, ".")
        GoTests([name]).report(events, 0, report)
        assert recording.is_file() and report.is_file()
    else:
        with pytest.raises(ValueError, match="unexpected test 'TestPets/error'"):
            GoTests.record(recording, ".")
        with pytest.raises(ValueError, match="unexpected test 'TestPets/error'"):
            GoTests([name]).report(events, 0, report)
        assert not recording.exists() and not report.exists()
