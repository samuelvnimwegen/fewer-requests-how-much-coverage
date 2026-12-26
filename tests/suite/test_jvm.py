import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from zipfile import ZipFile

import pytest

from lesstests import cli
from lesstests.suite.jvm import SUPPORT, Listener
from lesstests.suite.watch import SuiteJoin, Watch


@pytest.mark.parametrize("framework", ["junit", "testng"])
def test_listener_uses_the_cache_and_packages_just_its_own_classes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], framework: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path / "gradle"))
    with pytest.raises(ValueError, match="--classpath"):
        Listener(framework).classpath()
    if framework == "junit":
        jar = tmp_path / ".m2/repository/org/junit/platform/junit-platform-launcher/1.10/launcher.jar"
        service, name = "org.junit.platform.launcher.TestExecutionListener", "JUnitMarks"
    else:
        jar = tmp_path / "gradle/caches/modules-2/files-2.1/org.testng/testng/7.8/hash/testng.jar"
        service, name = "org.testng.ITestNGListener", "TestNGMarks"
    jar.parent.mkdir(parents=True)
    jar.touch()

    def compile_listener(args: list[str], check: bool) -> subprocess.CompletedProcess[str]:
        assert args[args.index("-classpath") + 1] == str(jar)
        assert args[-2:] == [SUPPORT / "SuiteMark.java", SUPPORT / f"{name}.java"]
        assert all(Path(file).is_file() for file in args[-2:])
        classes = Path(args[args.index("-d") + 1]) / "lesstests"
        classes.mkdir()
        (classes / f"{name}.class").touch()
        return subprocess.CompletedProcess(args, 0)

    def serve(watch, ready):
        with watch:
            ready()

    monkeypatch.setattr(Watch, "serve", serve)
    monkeypatch.setattr(subprocess, "run", compile_listener)
    folder = tmp_path / "run folder"
    cli.main(["watch", "--runner", framework, "--listen", "0", "--upstream", "1", "--out", str(folder)])
    _, maven, gradle = map(shlex.split, capsys.readouterr().out.splitlines())
    assert maven[0] == gradle[0] == f"LESSTESTS_MARKS={folder / 'marks.jsonl'}"
    assert f"-Dmaven.test.additionalClasspath={folder / 'lesstests.jar'}" in maven
    assert str(folder / "lesstests.gradle") in gradle
    assert (folder / "lesstests.gradle").is_file()
    with ZipFile(folder / "lesstests.jar") as archive:
        assert archive.read(f"META-INF/services/{service}") == f"lesstests.{name}\n".encode()
        assert archive.namelist() == [f"lesstests/{name}.class", f"META-INF/services/{service}"]


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_java_marks_share_the_proxy_clock_and_append_across_forks(tmp_path: Path) -> None:
    harness = tmp_path / "Fork.java"
    harness.write_text(
        """
        package lesstests;
        class Fork {
            public static void main(String[] args) {
                SuiteMark mark = new SuiteMark();
                mark.test = args[0];
                mark.include(SuiteMark.Outcome.failed);
                mark.include(SuiteMark.Outcome.skipped);
                mark.end = SuiteMark.now();
                mark.write();
            }
        }
        """
    )
    subprocess.run(["javac", "-d", tmp_path, SUPPORT / "SuiteMark.java", harness], check=True)
    path = tmp_path / "marks.jsonl"
    before = time.time_ns()
    tests = ['a.Pets$Group#reads "one"', "a.Other#two"]
    for test in tests:
        subprocess.run(
            ["java", "-cp", tmp_path, "lesstests.Fork", test],
            env={**os.environ, "LESSTESTS_MARKS": str(path)},
            check=True,
        )
    after = time.time_ns()
    marks = SuiteJoin.read(path).marks
    assert [mark.test for mark in marks] == tests
    assert all(mark.outcome == "failed" and before <= mark.start_ns <= mark.end_ns <= after for mark in marks)


def test_a_previous_run_is_never_mixed_with_the_next_one(tmp_path: Path) -> None:
    marks = tmp_path / "marks.jsonl"
    marks.write_text("previous run")
    with pytest.raises(ValueError, match="fresh run folder"):
        Listener("junit").build(tmp_path, None)
    assert marks.read_text() == "previous run"
