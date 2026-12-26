import subprocess
import sys
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording

pytest.importorskip("resource", reason="Needs a limit on the file size")

FULL = """
import resource, sys
from lesstests.cli import main
resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[1]),) * 2)
main(sys.argv[2:])
"""


@pytest.mark.parametrize("lines", [0, 1, 2])
def test_a_full_disk_leaves_no_short_list_next_to_an_earlier_order(tmp_path: Path, lines: int) -> None:
    """Requirement: A list that lost tests must not pass repair because an earlier run left a good order."""
    tests = ["first", "second", "third"]
    calls = [Call(test, "GET", f"/{test}", 200) for test in tests]
    source, out = tmp_path / "suite.jsonl", tmp_path / "pick"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
    command = ["reduce", "--recording", str(source), "--out", str(out), "--budgets", "100", "cover"]
    cli.main(command)
    assert (out / "cover.txt").read_text().split() == tests

    room = len("".join(f"{test}\n" for test in tests[:lines]))
    stopped = subprocess.run([sys.executable, "-c", FULL, str(room), *command], capture_output=True, text=True)
    assert stopped.returncode == 2 and "File too large" in stopped.stderr
    assert not list(out.iterdir())
    cli.main(command)
    assert (out / "cover.txt").read_text() == (out / "order.txt").read_text() == "first\nsecond\nthird\n"
