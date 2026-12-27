import os
import shutil
import subprocess
from pathlib import Path

import pytest
from java_harness import JavaHarness

from lesstests.suite.jvm import SUPPORT
from lesstests.suite.watch import SuiteJoin
from tests.suite.test_junit_cancellation import write_stubs

pytestmark = pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")

ITEMS = """
package lesstests;

import java.util.List;
import org.junit.platform.engine.TestExecutionResult;
import org.junit.platform.engine.support.descriptor.*;
import org.junit.platform.launcher.*;

public class Items {
    final String uri;
    Items(String uri) { this.uri = uri; }
    public Object getRequest() { return this; }
    public Object getResponse() { return this; }
    public String getMethod() { return "GET"; }
    public String getRequestURI() { return uri; }
    public String getQueryString() { return null; }
    public int getStatus() { return 200; }
    public byte[] getContentAsByteArray() { return new byte[0]; }
    public boolean isAsyncStarted() { return false; }

    public static void main(String[] args) {
        SuiteMark.afterTest = SpringCalls::flush;
        var listener = new JUnitMarks();
        var type = new TestIdentifier("type", null, new ClassSource());
        var names = List.of("first", "interrupted", "last");
        var tests = names.stream().map(n -> new TestIdentifier(n, type, new MethodSource(n))).toList();
        listener.testPlanExecutionStarted(new TestPlan(tests));
        for (var test : tests) {
            listener.executionStarted(test);
            if (test == tests.get(1)) Thread.currentThread().interrupt();
            SpringCalls.mvc(new Items("/" + test.getUniqueId()));
            listener.executionFinished(test, new TestExecutionResult());
            System.out.print(Thread.currentThread().isInterrupted() + " ");
        }
        listener.testPlanExecutionFinished(new TestPlan(tests));
        System.out.print(Thread.interrupted());
    }
}
"""


def test_a_test_that_leaves_its_thread_interrupted_keeps_its_row_and_the_flag(tmp_path: Path) -> None:
    write_stubs(tmp_path)
    (tmp_path / "Items.java").write_text(ITEMS)
    support = [SUPPORT / f"{name}.java" for name in ("SuiteMark", "SpringCalls", "JUnitMarks")]
    subprocess.run(["javac", "-d", tmp_path, *support, *tmp_path.glob("*.java")], check=True)
    marks = tmp_path / "marks.jsonl"
    command = ["java", "-cp", tmp_path, "lesstests.Items"]
    result = subprocess.run(
        command, env={**os.environ, "LESSTESTS_MARKS": str(marks)}, capture_output=True, text=True, check=True
    )
    assert result.stdout == "false true true true"
    join = SuiteJoin.read(marks)
    names = ["first", "interrupted", "last"]
    assert [(mark.test, mark.outcome) for mark in join.marks] == [(f"Api#{name}", "passed") for name in names]
    calls = join.run_folder(tmp_path).calls
    assert [(call.test, call.target) for call in calls] == [(f"Api#{name}", f"/{name}") for name in names]


LATE = """
package lesstests;

import java.io.UncheckedIOException;
import java.nio.file.Path;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.locks.LockSupport;

class Late {
    public static void main(String[] args) throws Exception {
        Path log = Path.of(args[0]);
        String text = "x".repeat(20000);
        Thread test = Thread.currentThread();
        var turns = new SynchronousQueue<Integer>();
        var done = new SynchronousQueue<Integer>();
        Thread timeout = new Thread(() -> {
            try {
                while (true) {
                    int turn = turns.take();
                    LockSupport.parkNanos(turn % 40 * 5000L);
                    test.interrupt();
                    done.put(turn);
                }
            } catch (InterruptedException stop) {
                throw new AssertionError(stop);
            }
        });
        timeout.setDaemon(true);
        timeout.start();
        for (int turn = 0; turn < 400; turn++) {
            turns.put(turn);
            SuiteMark.append(log, turn + " " + text + "\\n");
            // The test still sees the interrupt, whenever it came.
            while (!Thread.interrupted()) Thread.onSpinWait();
            done.take();
        }
        test.interrupt();
        try {
            SuiteMark.append(log.getParent(), "a folder is no log");
        } catch (UncheckedIOException broken) {
            System.out.print("broken " + Thread.interrupted());
        }
    }
}
"""


def test_an_interrupt_during_the_writing_neither_loses_nor_repeats_a_row(
    tmp_path: Path, java_harness: JavaHarness
) -> None:
    source = tmp_path / "Late.java"
    source.write_text(LATE)
    java_harness.compile(source, tmp_path)
    log = tmp_path / "log/rows"
    log.parent.mkdir()
    command = ["java", "-cp", tmp_path, "lesstests.Late", log]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert result.stdout == "broken true"
    assert log.read_text().splitlines() == [f"{turn} {'x' * 20000}" for turn in range(400)]
