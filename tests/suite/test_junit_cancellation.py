import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.jvm import SUPPORT
from lesstests.suite.watch import SuiteJoin

STUBS = {
    "engine.FilterResult": """public class FilterResult {
        public static FilterResult excluded(String reason) { return null; }
        public static FilterResult included(String reason) { return null; }
    }""",
    "engine.TestDescriptor": """public interface TestDescriptor {
        boolean isTest(); boolean isContainer(); java.util.Optional<Object> getSource();
    }""",
    "engine.TestExecutionResult": """public class TestExecutionResult {
        public enum Status { SUCCESSFUL, ABORTED, FAILED }
        public Status getStatus() { return Status.SUCCESSFUL; }
    }""",
    "engine.support.descriptor.ClassSource": "public class ClassSource {}",
    "engine.support.descriptor.MethodSource": """public class MethodSource {
        public String getClassName() { return "Api"; }
        public String getMethodName() { return "visit"; }
    }""",
    "launcher.PostDiscoveryFilter": """public interface PostDiscoveryFilter {
        org.junit.platform.engine.FilterResult apply(org.junit.platform.engine.TestDescriptor d);
    }""",
    "launcher.TestExecutionListener": """public interface TestExecutionListener {
        void testPlanExecutionStarted(TestPlan p);
        void testPlanExecutionFinished(TestPlan p);
        void executionStarted(TestIdentifier t);
        void executionSkipped(TestIdentifier t, String reason);
        void executionFinished(TestIdentifier t, org.junit.platform.engine.TestExecutionResult r);
    }""",
    "launcher.TestIdentifier": """public class TestIdentifier {
        final String id;
        public TestIdentifier() { this("visit"); }
        public TestIdentifier(String id) { this.id = id; }
        public boolean isTest() { return true; }
        public java.util.Optional<Object> getSource() {
            if (id.startsWith("[engine:kotest]")) return java.util.Optional.empty();
            return java.util.Optional.of(new org.junit.platform.engine.support.descriptor.MethodSource());
        }
        public String getUniqueId() { return id; }
    }""",
    "launcher.TestPlan": """public class TestPlan {
        public java.util.Optional<TestIdentifier> getParent(TestIdentifier t) { return java.util.Optional.empty(); }
        public java.util.Set<TestIdentifier> getDescendants(TestIdentifier t) { return java.util.Set.of(); }
    }""",
}


def write_stubs(folder: Path) -> None:
    """Write the few classes of the JUnit Platform that the listener uses."""
    for key, source in STUBS.items():
        package, _, name = key.rpartition(".")
        (folder / f"{name}.java").write_text(f"package org.junit.platform.{package}; {source}")


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_a_cancelled_junit_plan_cannot_publish_ordinary_skips(tmp_path: Path) -> None:
    write_stubs(tmp_path)
    (tmp_path / "Skip.java").write_text("""
import org.junit.platform.launcher.*;
class Skip {
    public static void main(String[] args) {
        var listener = new lesstests.JUnitMarks();
        var plan = new TestPlan();
        listener.testPlanExecutionStarted(plan);
        listener.executionSkipped(new TestIdentifier(), args[0]);
        listener.testPlanExecutionFinished(plan);
    }
}
""")
    sources = [SUPPORT / "SuiteMark.java", SUPPORT / "JUnitMarks.java", *tmp_path.glob("*.java")]
    subprocess.run(["javac", "-d", tmp_path, *sources], check=True)
    for reason in ("disabled", "Execution cancelled"):
        marks = tmp_path / f"{reason}.jsonl"
        subprocess.run(
            ["java", "-cp", tmp_path, "Skip", reason],
            env={**os.environ, "LESSTESTS_MARKS": str(marks)},
            check=True,
        )
        if reason == "disabled":
            assert SuiteJoin.read(marks).marks[0].outcome == "skipped"
        else:
            with pytest.raises(ValueError, match="cancelled.*skipAfterFailureCount"):
                SuiteJoin.read(marks)


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_requests_of_tests_without_a_method_name_get_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_stubs(tmp_path)
    (tmp_path / "Run.java").write_text("""
package lesstests;
import java.nio.file.Path;
import org.junit.platform.launcher.*;
class Run {
    public static void main(String[] args) {
        var listener = new JUnitMarks();
        var plan = new TestPlan();
        listener.testPlanExecutionStarted(plan);
        for (String id : new String[] {"visit", "[engine:kotest]/[spec:Pets]/[test:one]"}) {
            var node = new TestIdentifier(id);
            listener.executionStarted(node);
            SuiteMark.append(Path.of(args[0]), "{\\"ns\\":" + SuiteMark.now()
                    + ",\\"method\\":\\"GET\\",\\"target\\":\\"/\\",\\"status\\":200}\\n");
            listener.executionFinished(node, new org.junit.platform.engine.TestExecutionResult());
        }
        listener.testPlanExecutionFinished(plan);
    }
}
""")
    sources = [SUPPORT / "SuiteMark.java", SUPPORT / "JUnitMarks.java", *tmp_path.glob("*.java")]
    subprocess.run(["javac", "-d", tmp_path, *sources], check=True)
    environment = {**os.environ, "LESSTESTS_MARKS": str(tmp_path / "marks.jsonl")}
    command = ["java", "-cp", tmp_path, "lesstests.Run", tmp_path / "exchanges.jsonl"]
    subprocess.run(command, env=environment, check=True)
    cli.main(["join", "--run", str(tmp_path)])
    output = capsys.readouterr()
    assert "1 tests (1 passed), 1 requests with a test, 1 outside every test" in output.out
    assert "Warning: Some requests came from kotest tests." in output.err
