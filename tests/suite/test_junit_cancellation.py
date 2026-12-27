import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.jvm import SUPPORT
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.watch import SuiteJoin

STUBS = {
    "engine.FilterResult": """public class FilterResult {
        public static FilterResult excluded(String reason) { return null; }
        public static FilterResult included(String reason) { return null; }
    }""",
    "engine.TestDescriptor": """public interface TestDescriptor {
        boolean isTest(); boolean isContainer(); java.util.Optional<Object> getSource();
    }""",
    "engine.TestExecutionResult": """public record TestExecutionResult(Status getStatus) {
        public enum Status { SUCCESSFUL, ABORTED, FAILED }
        public TestExecutionResult() { this(Status.SUCCESSFUL); }
    }""",
    "engine.support.descriptor.ClassSource": "public class ClassSource {}",
    "engine.support.descriptor.MethodSource": """public record MethodSource(String getMethodName) {
        public String getClassName() { return "Api"; }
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
    "launcher.TestIdentifier": """public record TestIdentifier(String getUniqueId, TestIdentifier parent,
                                                                 Object source) {
        public TestIdentifier(String id) {
            this(id, null, id.startsWith("[engine:kotest]") ? null
                    : new org.junit.platform.engine.support.descriptor.MethodSource("visit"));
        }
        public boolean isTest() { return parent != null || source == null; }
        public java.util.Optional<Object> getSource() { return java.util.Optional.ofNullable(source); }
    }""",
    "launcher.TestPlan": """public record TestPlan(java.util.List<TestIdentifier> nodes) {
        public TestPlan() { this(java.util.List.of()); }
        public java.util.Optional<TestIdentifier> getParent(TestIdentifier t) {
            return java.util.Optional.ofNullable(t.parent());
        }
        public java.util.Set<TestIdentifier> getDescendants(TestIdentifier t) {
            return nodes.stream().filter(n -> t.equals(n.parent())).collect(java.util.stream.Collectors.toSet());
        }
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
import java.util.List;
import org.junit.platform.engine.TestExecutionResult;
import org.junit.platform.engine.support.descriptor.*;
import org.junit.platform.launcher.*;
class Skip {
    public static void main(String[] args) {
        var listener = new lesstests.JUnitMarks();
        var type = new TestIdentifier("type", null, new ClassSource());
        var visit = new TestIdentifier("visit", type, new MethodSource("visit"));
        var other = new TestIdentifier("other", type, new MethodSource("other"));
        var plan = new TestPlan(List.of(type, visit, other));
        listener.testPlanExecutionStarted(plan);
        if (args[0].equals("rerun")) {
            // JUnit names no method when the setup of a class fails. The build then runs one of them again.
            listener.executionStarted(type);
            listener.executionFinished(type, new TestExecutionResult(TestExecutionResult.Status.FAILED));
            listener.testPlanExecutionFinished(plan);
            listener.testPlanExecutionStarted(plan);
            listener.executionStarted(visit);
            listener.executionFinished(visit, new TestExecutionResult(TestExecutionResult.Status.SUCCESSFUL));
        } else listener.executionSkipped(visit, args[0]);
        listener.testPlanExecutionFinished(plan);
    }
}
""")
    sources = [SUPPORT / "SuiteMark.java", SUPPORT / "JUnitMarks.java", *tmp_path.glob("*.java")]
    subprocess.run(["javac", "-d", tmp_path, *sources], check=True)
    for reason in ("disabled", "rerun", "Execution cancelled"):
        marks = tmp_path / f"{reason}.jsonl"
        subprocess.run(
            ["java", "-cp", tmp_path, "Skip", reason],
            env={**os.environ, "LESSTESTS_MARKS": str(marks)},
            check=True,
        )
        if reason == "disabled":
            assert SuiteJoin.read(marks).marks[0].outcome == "skipped"
        elif reason == "rerun":
            joined = SuiteJoin.read(marks)
            first = next(mark.start_ns for mark in joined.marks if mark.test == "Api#visit")
            requests = tmp_path / "requests.jsonl"
            requests.write_text(json.dumps({"ns": first, "method": "GET", "target": "/first", "status": 500}))
            recording = joined.recording(requests)
            assert recording.outcomes == {"Api#visit": "passed", "Api#other": "failed"}
            assert (recording.calls, joined.retried) == ([], 1)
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


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_a_repeated_row_keeps_the_requests_of_the_rows_that_passed(tmp_path: Path) -> None:
    """Surefire repeats only the failing row of a parameterized test."""
    write_stubs(tmp_path)
    (tmp_path / "Rows.java").write_text("""
package lesstests;
import java.nio.file.Path;
import org.junit.platform.engine.TestExecutionResult;
import org.junit.platform.engine.TestExecutionResult.Status;
import org.junit.platform.launcher.*;
class Rows {
    static void send(String log, String target) {
        SuiteMark.append(Path.of(log), "{\\"ns\\":" + SuiteMark.now()
                + ",\\"method\\":\\"GET\\",\\"target\\":\\"" + target + "\\",\\"status\\":200}\\n");
    }
    public static void main(String[] args) {
        var listener = new JUnitMarks();
        var method = new TestIdentifier("visit");
        for (String[] plan : new String[][] {{"1 /one", "2 /lost", "3 /three"}, {"2 /two"}}) {
            listener.testPlanExecutionStarted(new TestPlan());
            listener.executionStarted(method);
            var open = args[1].equals("parallel") ? new TestIdentifier("visit/0", method, null) : null;
            if (open != null) listener.executionStarted(open);
            for (String row : plan) {
                var node = new TestIdentifier("visit/" + row.charAt(0), method, null);
                listener.executionStarted(node);
                send(args[0], row.substring(2));
                var status = row.endsWith("lost") ? Status.FAILED : Status.SUCCESSFUL;
                listener.executionFinished(node, new TestExecutionResult(status));
            }
            if (open != null) listener.executionFinished(open, new TestExecutionResult());
            send(args[0], "/after" + plan.length);
            listener.executionFinished(method, new TestExecutionResult());
            listener.testPlanExecutionFinished(new TestPlan());
        }
    }
}
""")
    sources = [SUPPORT / "SuiteMark.java", SUPPORT / "JUnitMarks.java", *tmp_path.glob("*.java")]
    subprocess.run(["javac", "-d", tmp_path, *sources], check=True)
    for kind, targets in (("serial", ["/one", "/three", "/two", "/after1"]), ("parallel", ["/two", "/after1"])):
        run = tmp_path / kind
        run.mkdir()
        environment = {**os.environ, "LESSTESTS_MARKS": str(run / "marks.jsonl")}
        command = ["java", "-cp", tmp_path, "lesstests.Rows", run / "exchanges.jsonl", kind]
        subprocess.run(command, env=environment, check=True)
        join = SuiteJoin.read(run / "marks.jsonl")
        recording = join.recording(run / "exchanges.jsonl")
        assert [mark.outcome for mark in join.marks] == ["failed", "passed"]
        assert (recording.outcomes, recording.retried) == ({"Api#visit": "passed"}, ["Api#visit"])
        assert [call.target for call in recording.calls] == targets
        assert recording.unowned == join.retried == 6 - len(targets)
        assert recording.mixed_rows == ({"Api#visit": 4} if kind == "parallel" else {})


def test_a_test_with_rows_and_no_retry_is_not_retried(tmp_path: Path) -> None:
    mark = {
        "test": "Api#many",
        "start_ns": 1,
        "end_ns": 9,
        "row": "m",
        "outcome": "passed",
        "rows": [["a", 3], ["b", 6]],
    }
    marks = tmp_path / "marks.jsonl"
    marks.write_text(json.dumps(mark))
    assert SuiteJoin.read(marks).again == []


def test_a_retry_that_mixes_its_rows_keeps_the_test(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The request to /one ran only in the first attempt, and nothing says that its row passed."""
    marks = [("Api#many", 0, "m", "failed"), ("Api#other", 10, "o", "passed"), ("Api#many", 20, "m", "passed")]
    rows = [{"test": t, "start_ns": n, "end_ns": n + 9, "row": row, "outcome": end} for t, n, row, end in marks]
    (tmp_path / "marks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    calls = [{"ns": n, "method": "GET", "target": f"/{name}"} for n, name in ((1, "one"), (11, "two"), (12, "more"))]
    calls += [{"ns": 21, "method": "GET", "target": "/two"}]
    body = {"status": 200, "request_body": "", "answer_body": ""}
    (tmp_path / "exchanges.jsonl").write_text("".join(json.dumps(call | body) + "\n" for call in calls))
    recording = tmp_path / "suite.jsonl"
    for _ in range(2):
        cli.main(["join", "--run", str(tmp_path)])
        text = "1 retried test does not tell which data row sent a request, such as 'Api#many'. Every pick keeps it."
        assert text in capsys.readouterr().out
        assert SuiteRecording.load(recording).mixed_rows == {"Api#many": 1}
    cli.main(["reduce", "--recording", str(recording), "--out", str(tmp_path / "pick")])
    assert (tmp_path / "pick/cover.txt").read_text().split() == ["Api#many", "Api#other"]
    assert "It is always kept." in capsys.readouterr().out
    cli.main(["why", "--recording", str(recording), "--pick", str(tmp_path / "pick"), "Api#many"])
    assert "a retry does not tell which data row" in capsys.readouterr().out
