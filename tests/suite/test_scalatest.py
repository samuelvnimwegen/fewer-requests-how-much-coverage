import json
import os
import shlex
import shutil
import stat
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from lesstests import cli
from lesstests.suite.jvm import SUPPORT, Listener
from lesstests.suite.watch import SuiteJoin

TUPLE = """
package scala;

public class Tuple2 {
    final Object first;
    final Object second;
    public Tuple2(Object first, Object second) { this.first = first; this.second = second; }
    public Object _1() { return first; }
    public Object _2() { return second; }
}
"""

HARNESS = """
package lesstests;

import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import static java.util.concurrent.TimeUnit.MILLISECONDS;
import scala.Tuple2;

public class Engine {
    public static class Kit { public Kit materializer() { return this; } }
    public static class Body {
        final String text;
        Body(String text) { this.text = text; }
        public CompletionStage<Body> toStrict(long millis, Kit kit) {
            return text == null ? CompletableFuture.failedFuture(new IllegalStateException("consumed"))
                    : CompletableFuture.supplyAsync(() -> this, CompletableFuture.delayedExecutor(9, MILLISECONDS));
        }
        public Body getData() { return this; }
        public java.nio.ByteBuffer asByteBuffer() { return java.nio.ByteBuffer.wrap(text.getBytes()); }
    }
    public static class Request {
        final String uri;
        final Body body;
        public Request(String uri, String body) { this.uri = uri; this.body = new Body(body); }
        public Request method() { return this; }
        public String value() { return "POST"; }
        public Request uri() { return this; }
        public String toRelative() { return uri; }
        public Body entity() { return body; }
    }
    public static class Result {
        final Kit $outer = new Kit();
        final int status;
        final Body body;
        public Result(int status, String body) { this.status = status; this.body = new Body(body); }
        public boolean handled() { return status > 0; }
        public Result rawResponse() { return this; }
        public Result response() { entity(); return this; }
        public Result status() { return this; }
        public int intValue() { return status; }
        public Body entity() {
            if (body.text == null) throw new IllegalStateException("the stream broke");
            return body;
        }
    }

    static boolean chosen(String name) throws Exception {
        return !(boolean) ((Tuple2) ScalaCalls.filter(new Tuple2(false, false), name, "lesstests.Engine"))._1();
    }

    static void call(String uri, String body, int status, String answer) {
        ScalaCalls.route(new Result(status, answer), new Request(uri, body));
    }

    public static void main(String[] args) throws Exception {
        SuiteMark.afterTest = ScalaCalls::flush;
        Engine suite = new Engine();
        // An async suite filters both tests before the first one starts.
        boolean second = chosen("reads a \\"b\\"");
        if (chosen("adds")) {
            call("/before", "", 200, "each");
            ScalaCalls.report(suite, "adds", "reportTestStarting");
            call("/pets?q=%2F", "sent", 201, "made");
            call("/used", null, 200, "");
            call("/cut", "", 200, null);
            call("/rejected", "sent", 0, "");
            Thread.currentThread().interrupt();
            ScalaCalls.report(suite, "adds", "reportTestSucceeded");
            if (!Thread.interrupted()) throw new AssertionError();
        }
        if (second) {
            ScalaCalls.report(suite, "reads a \\"b\\"", "reportTestStarting");
            call("/pets", "", 200, "all");
            ScalaCalls.report(suite, "reads a \\"b\\"", "reportTestSucceeded");
        }
        if (chosen("later")) ScalaCalls.report(suite, "later", "reportTestIgnored");
        chosen("broken fixture");
        ScalaCalls.done();
    }
}
"""


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_scalatest_windows_hold_the_fixture_and_the_calls_of_one_test(tmp_path: Path) -> None:
    sources = [tmp_path / "Tuple2.java", tmp_path / "Engine.java"]
    for path, text in zip(sources, (TUPLE, HARNESS), strict=True):
        path.write_text(text)
    support = [SUPPORT / f"{name}.java" for name in ("SuiteMark", "SpringCalls", "ScalaCalls")]
    subprocess.run(["javac", "-proc:none", "-d", tmp_path, *support, *sources], check=True)

    def run(name: str, **settings: str) -> SuiteJoin:
        marks = tmp_path / name / "marks.jsonl"
        marks.parent.mkdir()
        command = ["java", "-cp", tmp_path, "lesstests.Engine"]
        subprocess.run(command, env={**os.environ, "LESSTESTS_MARKS": str(marks), **settings}, check=True)
        return SuiteJoin.read(marks)

    join = run("all")
    outcomes = {mark.test.split("#")[1]: mark.outcome for mark in join.marks}
    assert outcomes == {"adds": "passed", 'reads a "b"': "passed", "later": "skipped", "broken fixture": "failed"}
    exchanges = tmp_path / "all/exchanges.jsonl"
    assert stat.S_IMODE(exchanges.stat().st_mode) == 0o600
    calls = join.run_folder(tmp_path / "all").calls
    assert [call.test.split("#")[1] for call in calls] == ["adds"] * 5 + ['reads a "b"']
    before, made, used, cut, rejected, _ = calls
    assert (before.target, before.answer_body) == ("/before", b"each")
    assert (made.target, made.status, made.request_body, made.answer_body) == ("/pets?q=%2F", 201, b"sent", b"made")
    assert (used.incomplete_upload, cut.incomplete_upload, cut.answer_body) == (True, False, b"")
    assert (rejected.status, rejected.incomplete_upload) == (None, True)
    assert (join.unanswered, join.incomplete, join.unowned) == (1, 2, 0)
    pick = tmp_path / "cover.txt"
    pick.write_text('lesstests.Engine#reads a "b"\n')
    assert {mark.test for mark in run("pick", LESSTESTS_TESTS=str(pick)).marks} == {'lesstests.Engine#reads a "b"'}


def test_scalatest_command_attaches_an_agent_with_the_asm_of_the_scala_compiler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if len(str(tmp_path).split()) > 1:
        pytest.skip("sbt cannot load an agent from a temporary folder with a space")
    monkeypatch.setenv("COURSIER_CACHE", str(tmp_path / "v1"))
    folder = tmp_path / "run"
    command = ["watch", "--runner", "scalatest", "--in-process", "--out", str(folder)]
    with pytest.raises(SystemExit):
        cli.main(command)
    assert "Scala compiler" in capsys.readouterr().err
    root = tmp_path / "v1/https/repo1.maven.org/maven2/org/scala-lang"
    for name in (
        "scala-compiler/2.13.9/scala-compiler-2.13.9.jar",
        "scala-compiler/2.13.16/scala-compiler-2.13.16.jar",
    ):
        jar = root / name
        jar.parent.mkdir(parents=True)
        with ZipFile(jar, "w") as archive:
            archive.writestr("scala/tools/asm/ClassReader.class", jar.stem)

    def compile_agent(args: list[str], check: bool) -> subprocess.CompletedProcess[str]:
        names = {Path(file).name for file in args}
        assert {"ScalaAgent.java", "ScalaCalls.java", "SpringCalls.java", "SuiteMark.java"} <= names
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", compile_agent)
    cli.main(command)
    words = shlex.split(capsys.readouterr().out)
    assert words[:2] == [
        f"LESSTESTS_MARKS={folder / 'marks.jsonl'}",
        f"JAVA_TOOL_OPTIONS=-javaagent:{folder / 'lesstests.jar'}=calls",
    ]
    assert words[2:7] == [
        "sbt",
        "--server",
        "set every fork := true",
        "set every testForkedParallel := false",
        "testOnly *",
    ]
    with ZipFile(folder / "lesstests.jar") as archive:
        assert b"Premain-Class: lesstests.ScalaAgent\n" in archive.read("META-INF/MANIFEST.MF")
        assert archive.read("scala/tools/asm/ClassReader.class") == b"scala-compiler-2.13.16"
        assert not any(name.startswith("META-INF/services") for name in archive.namelist())
    Listener("scalatest").build(tmp_path / "proxy", None)
    assert not (tmp_path / "proxy/exchanges.jsonl").exists()


ARROWS = ("RouteTest$TildeArrow$$anon$1", "RouteTest$TildeBangArrow$$anon$2", "RouteTest$$anon$3", "RouteTest$$anon$14")
ROUTE_TEST = """
package %s.http.scaladsl.testkit;

import lesstests.Engine;
import lesstests.ScalaCalls;

public class Routes {
    static class RouteTestResult extends Engine.Result {
        final Engine.Kit $outer = new Engine.Kit();
        RouteTestResult() { super(200, "ok"); }
    }

    public static void run() {
        ScalaCalls.report(new Routes(), "calls", "reportTestStarting");
        %s
        ScalaCalls.report(new Routes(), "calls", "reportTestSucceeded");
    }
}
"""


def test_agent_loaded_twice_finds_route_tests_of_scala_2_and_scala_3(tmp_path: Path) -> None:
    package = "jdk.internal.org.objectweb.asm"
    compilers = [
        javac
        for javac in sorted(Path("/usr/lib/jvm").glob("*/bin/javac"))
        if not subprocess.run(
            [javac.with_name("javap"), "--module", "java.base", f"{package}.ClassReader"],
            capture_output=True,
            check=False,
        ).returncode
    ]
    if not compilers:
        pytest.skip("needs a JDK that holds ASM")
    javac = compilers[0]
    sources = tmp_path / "sources"
    sources.mkdir()
    for name in ("ScalaAgent", "ScalaCalls", "SpringCalls", "SuiteMark"):
        text = (SUPPORT / f"{name}.java").read_text()
        (sources / f"{name}.java").write_text(text.replace("scala.tools.asm", package))
    (sources / "Tuple2.java").write_text(TUPLE)
    (sources / "Engine.java").write_text(HARNESS)
    kits = ("akka", "org.apache.pekko")
    for kit in kits:
        folder = sources / kit
        folder.mkdir()
        calls = [f'new {name}().apply(new Engine.Request("/{kit}/{i}", ""));' for i, name in enumerate(ARROWS)]
        (folder / "Routes.java").write_text(ROUTE_TEST % (kit, "\n        ".join(calls)))
        for name in ARROWS:
            (folder / f"{name}.java").write_text(
                f"package {kit}.http.scaladsl.testkit; class {name} {{ Routes.RouteTestResult "
                "apply(lesstests.Engine.Request request) { return new Routes.RouteTestResult(); } }"
            )
    runs = "".join(f"{kit}.http.scaladsl.testkit.Routes.run(); " for kit in kits)
    (sources / "Main.java").write_text(
        # Text with a regular expression is what the launcher of sbt does first.
        'public class Main { public static void main(String[] args) { "a.b".replaceAll("[.]", "-"); '
        f"{runs} lesstests.ScalaCalls.done(); }} }}"
    )
    export = ["--add-exports", f"java.base/{package}=ALL-UNNAMED"]
    classes = tmp_path / "classes"
    files = [str(file) for file in sources.rglob("*.java")]
    subprocess.run([javac, *export, "-proc:none", "-d", classes, *files], check=True)
    agent = tmp_path / "agent.jar"
    with ZipFile(agent, "w") as jar:
        jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nPremain-Class: lesstests.ScalaAgent\n\n")
    subprocess.run(
        # The start script of sbt loads the agent twice.
        [javac.with_name("java"), *export, *[f"-javaagent:{agent}=calls"] * 2, "-cp", classes, "Main"],
        env=os.environ | {"LESSTESTS_MARKS": str(tmp_path / "marks.jsonl")},
        check=True,
    )
    rows = map(json.loads, (tmp_path / "exchanges.jsonl").read_text().splitlines())
    assert [row["target"] for row in rows] == [f"/{kit}/{i}" for kit in kits for i in range(len(ARROWS))]


@pytest.mark.parametrize("scala", [True, False])
def test_join_explains_a_scalatest_recording_without_requests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], scala: bool
) -> None:
    with ZipFile(tmp_path / "lesstests.jar", "w") as jar:
        jar.writestr("lesstests/ScalaCalls.class" if scala else "lesstests/JUnitMarks.class", "")
    mark = {"test": "demo.RoutesSpec#lists pets", "start_ns": 10, "end_ns": 20, "outcome": "passed"}
    (tmp_path / "marks.jsonl").write_text(json.dumps(mark) + "\n")
    (tmp_path / "exchanges.jsonl").touch()
    cli.main(["join", "--run", str(tmp_path)])
    message = capsys.readouterr().err
    assert "No HTTP requests recorded." in message
    assert ("http4s route" in message) is scala
    assert ("scalatest-with-sbt" in message) is scala
    assert ("java-test-server-ports" in message) is not scala


def test_sbt_command_refuses_a_path_that_its_start_script_would_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Listener, "build", lambda *args, **kwargs: None)
    folder = tmp_path / "my run"
    with pytest.raises(SystemExit, match="path with a space"):
        cli.main(["watch", "--runner", "scalatest", "--in-process", "--out", str(folder)])
