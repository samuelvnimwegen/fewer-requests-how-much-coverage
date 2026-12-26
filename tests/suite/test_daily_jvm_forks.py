import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.jvm import SUPPORT
from lesstests.suite.plugin.lesstests_marks import LogStatus


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_discovery_only_fork_does_not_leave_an_unfinished_plan(tmp_path: Path) -> None:
    """Surefire can filter methods in a process which never starts a test plan."""
    harness = tmp_path / "People.java"
    harness.write_text("""
        package lesstests;
        class People {
            public static void main(String[] args) {
                if (args[0].equals("plan")) SuiteMark.begin();
                if (!SuiteMark.omit("lesstests.People#copy")) throw new AssertionError();
                if (args[0].equals("execute")) {
                    SuiteMark.begin();
                    SuiteMark mark = new SuiteMark();
                    mark.test = "lesstests.People#list";
                    mark.end = SuiteMark.now();
                    mark.write();
                    SuiteMark.finish();
                }
            }
        }
    """)
    subprocess.run(["javac", "-d", tmp_path, SUPPORT / "SuiteMark.java", harness], check=True)
    digest = hashlib.sha256((tmp_path / "lesstests/People.class").read_bytes()).hexdigest()
    rules = tmp_path / "rules"
    rules.write_text(f"lesstests.People#copy\t{digest}\tlesstests.People#list\t{digest}\n")
    marks = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_OMIT=str(rules), LESSTESTS_SOURCES="1")
    cmd = ["java", "-cp", str(tmp_path), "lesstests.People"]
    subprocess.run([*cmd, "discover"], env=env, check=True)
    subprocess.run([*cmd, "execute"], env=env, check=True)
    assert [row["outcome"] for row in LogStatus.rows(marks)] == ["omitted", "omitted", "passed"]

    # Filtering inside an unfinished plan must leave the log incomplete.
    subprocess.run([*cmd, "plan"], env=env, check=True)
    with pytest.raises(ValueError, match="marks.jsonl"):
        list(LogStatus.rows(marks))
    assert subprocess.run([*cmd, "discover"], env=env, check=False).returncode != 0


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_retried_jvm_method_cannot_supply_a_daily_source(tmp_path: Path) -> None:
    harness = tmp_path / "Retry.java"
    harness.write_text("""
        package lesstests;
        class Retry {
            public static void main(String[] args) {
                SuiteMark.begin();
                boolean first = true;
                for (String id : new String[]{"one", "two", "one", "two", "three"}) {
                    SuiteMark mark = new SuiteMark();
                    mark.test = "lesstests.Retry#" + id;
                    mark.end = mark.start;
                    if (id.equals("one") && first) mark.include(SuiteMark.Outcome.failed);
                    if (id.equals("two") && first) {
                        mark.row = "retry";
                        mark.include(SuiteMark.Outcome.skipped);
                    }
                    if (id.equals("two")) first = false;
                    mark.write();
                }
                SuiteMark.finish();
            }
        }
    """)
    subprocess.run(["javac", "-d", tmp_path, SUPPORT / "SuiteMark.java", harness], check=True)
    marks = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_SOURCES="1")
    subprocess.run(["java", "-cp", tmp_path, "lesstests.Retry"], env=env, check=True)
    rows = list(LogStatus.rows(marks))
    assert [row["outcome"] for row in rows] == ["failed", "skipped", "passed", "passed", "passed"]
    assert [row["row"] for row in rows] == ["data", "retry", "data", "data", "data"]
    assert all(not row.get("source") for row in rows[:4])
    assert rows[-1]["source"]
