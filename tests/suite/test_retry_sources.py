import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.watch import Watch


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_javascript_marks_do_not_offer_a_retried_test_as_a_witness(tmp_path: Path) -> None:
    script = r"""
const Marks = require(process.argv[1]);
const marks = new Marks();
for (const test of ["once", "twice"]) {
  marks.select(test, process.argv[1], [test]);
  if (test === "twice") {
    marks.start(test);
    marks.end(test, "failed");
  }
  marks.start(test);
  marks.end(test, "passed");
}
marks.write();
"""
    path = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(path), LESSTESTS_SOURCES="1")
    subprocess.run(["node", "-e", script, Watch.plugin_folder() / "marks.cjs"], env=env, check=True, timeout=5)
    first, *retry = map(json.loads, path.read_text().splitlines())
    assert len(first["source"]) == 64
    assert len(retry) == 2 and all("source" not in row for row in retry)
