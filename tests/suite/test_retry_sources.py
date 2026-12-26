import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.jvm import SUPPORT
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


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_jvm_marks_do_not_offer_a_retried_test_as_a_witness(tmp_path: Path) -> None:
    harness = tmp_path / "Attempts.java"
    harness.write_text("""
        package lesstests;
        class Attempts {
            static void send(String name, SuiteMark.Outcome result) {
                SuiteMark mark = new SuiteMark();
                mark.test = "lesstests.Attempts#" + name;
                mark.outcome = result;
                mark.end = SuiteMark.now();
                mark.write();
            }
            public static void main(String[] args) {
                send("once", SuiteMark.Outcome.passed);
                send("twice", SuiteMark.Outcome.failed);
                send("twice", SuiteMark.Outcome.passed);
                send("again", SuiteMark.Outcome.skipped);
                send("again", SuiteMark.Outcome.passed);
            }
        }
    """)
    subprocess.run(["javac", "-d", tmp_path, SUPPORT / "SuiteMark.java", harness], check=True)
    path = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(path), LESSTESTS_SOURCES="1")
    subprocess.run(["java", "-cp", str(tmp_path), "lesstests.Attempts"], env=env, check=True)
    first, *retry = map(json.loads, path.read_text().splitlines())
    assert len(first["source"]) == 64
    assert len(retry) == 4 and all("source" not in row for row in retry)
