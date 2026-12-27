import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from zipfile import ZipFile

import pytest
from java_harness import JavaHarness

from lesstests import cli
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.jvm import Listener


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_compiled_files_guard_both_the_test_and_its_witness(tmp_path: Path, java_harness: JavaHarness) -> None:
    harness = tmp_path / "DailyTest.java"
    harness.write_text("""
        package lesstests;
        class DailyTest {
            public static void main(String[] args) {
                System.out.println(SuiteMark.omit("lesstests.DailyTest#copy"));
                System.out.println(SuiteMark.omit("lesstests.DailyTest#newMethod"));
                SuiteMark.begin();
                SuiteMark.finish();
            }
        }
        class Witness {}
    """)
    java_harness.compile(harness, tmp_path)
    test = tmp_path / "lesstests/DailyTest.class"
    witness = tmp_path / "lesstests/Witness.class"
    digest = hashlib.sha256(test.read_bytes()).hexdigest()
    owner_digest = hashlib.sha256(witness.read_bytes()).hexdigest()
    rules = tmp_path / "rules"
    rules.write_text(f"lesstests.DailyTest#copy\t{digest}\tlesstests.Witness#kept\t{owner_digest}\n")
    marks = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_OMIT=str(rules), LESSTESTS_SOURCES="1")
    cmd = ["java", "-cp", str(tmp_path), "lesstests.DailyTest"]
    assert subprocess.check_output(cmd, env=env, text=True).splitlines() == ["true", "false"]
    assert json.loads(marks.read_text())["source"] == digest
    # Discovery in the next fork can omit a method before its plan starts.
    assert subprocess.check_output(cmd, env=env, text=True).splitlines() == ["true", "false"]
    witness.write_bytes(b"changed")
    assert subprocess.check_output(cmd, env=env, text=True).splitlines() == ["false", "false"]
    witness.unlink()
    assert subprocess.check_output(cmd, env=env, text=True).splitlines() == ["false", "false"]


@pytest.mark.parametrize("runner,build", [("junit", "mvn"), ("testng", "gradlew")])
@pytest.mark.parametrize("outcome,status", [("passed", 0), ("skipped", 1), ("missing", 1)])
def test_daily_checks_the_actual_build_results(
    tmp_path: Path,
    runner: str,
    build: str,
    outcome: str,
    status: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def compile_listener(args, check):
        Path(args[args.index("-d") + 1], "lesstests").mkdir()
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", compile_listener)

    def classpath(self: Listener, spring: bool = False) -> str:
        assert not spring
        return "runner.jar"

    monkeypatch.setattr(Listener, "classpath", classpath)
    monkeypatch.setenv("LESSTESTS_JAR", "old.jar")
    binary = tmp_path / build
    binary.write_text("""#!/bin/sh
printf '%s\n' "$@" > arguments
printf '%s' "$LESSTESTS_JAR" > override
cp "$LESSTESTS_OMIT" rules
cp "$(dirname "$LESSTESTS_MARKS")/lesstests.jar" copy.jar
cat results > "$LESSTESTS_MARKS"
""")
    binary.chmod(0o700)
    monkeypatch.chdir(tmp_path)
    digest = "d" * 64
    kept, copy = "Api#kept", "Api#copy"
    plan = {
        "version": 1,
        "recorded": int(time.time()),
        "sources": {kept: digest, copy: digest},
        "dropped": {copy: [kept]},
    }
    Path("daily.json").write_text(DailyPlan.encode(plan))
    rows = [
        {"test": copy, "outcome": "omitted", "source": digest},
        {"test": "Api#newTest", "outcome": "passed", "source": "e" * 64},
    ]
    if outcome != "missing":
        rows.append({"test": kept, "outcome": outcome, "source": digest})
    Path("results").write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(SystemExit) as result:
        cli.main(["daily-jvm", "--runner", runner, "--plan", "daily.json", "--", str(binary), "test"])
    assert result.value.code == status
    if not status:
        binary.write_text(binary.read_text() + 'echo started > "$LESSTESTS_MARKS.status"\n')
        with pytest.raises(SystemExit) as incomplete:
            cli.main(["daily-jvm", "--runner", runner, "--plan", "daily.json", "--", str(binary), "test"])
        assert incomplete.value.code == 2
    assert Path("override").read_text() == ""
    stdout = capsys.readouterr().out
    assert "1 left out, 1 new or changed" in stdout
    assert ("covering test" in stdout) == bool(status)
    assert Path("rules").read_text().splitlines() == [f"{copy}\t{digest}\t{kept}\t{digest}"]
    with ZipFile("copy.jar") as jar:
        if runner == "junit":
            assert "META-INF/services/org.junit.platform.launcher.PostDiscoveryFilter" in jar.namelist()
            assert "additionalClasspath" in Path("arguments").read_text()
        else:
            assert b"TestNGMarks$Daily" in jar.read("META-INF/services/org.testng.ITestNGListener")
            assert "--rerun-tasks" in Path("arguments").read_text()


def test_daily_jvm_stops_before_launch_when_a_plan_could_inject_a_rule(tmp_path: Path) -> None:
    plan = {"version": 1, "recorded": 1, "sources": {"Api#bad\nname": "a" * 64}, "dropped": {}}
    path = tmp_path / "daily.json"
    path.write_text(DailyPlan.encode(plan))
    with pytest.raises(SystemExit) as result:
        cli.main(["daily-jvm", "--runner", "junit", "--plan", str(path), "--", "mvn", "test"])
    assert result.value.code == 2
