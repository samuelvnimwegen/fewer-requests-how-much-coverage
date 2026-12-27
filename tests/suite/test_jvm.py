import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from zipfile import ZipFile

import pytest
from java_harness import JavaHarness

from lesstests import cli
from lesstests.suite.jvm import SUPPORT, Listener, MavenAgent
from lesstests.suite.watch import SuiteJoin, Watch


@pytest.mark.parametrize("framework", ["junit", "testng"])
def test_listener_uses_the_cache_and_packages_just_its_own_classes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], framework: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path / "gradle"))
    with pytest.raises(ValueError, match="--classpath") as missing:
        Listener(framework).classpath()
    assert ("junit-vintage-engine" in str(missing.value)) == (framework == "junit")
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
    recording = (folder / "lesstests.gradle").read_text().split("if (marks) {", 1)[1].split("if (tests) {", 1)[0]
    assert "task.doFirst { task.failFast = false }" in recording
    with ZipFile(folder / "lesstests.jar") as archive:
        assert archive.read(f"META-INF/services/{service}") == f"lesstests.{name}\n".encode()
        assert archive.namelist() == [f"lesstests/{name}.class", f"META-INF/services/{service}"]


def test_gradle_script_keeps_the_names_of_spock_features() -> None:
    script = (SUPPORT / "lesstests.gradle").read_text()

    # Groovy's replaceFirst reads a pattern, and a hash is a plain character there.
    assert "filter.includeTestsMatching(id.replaceFirst('#', '.'))" in script
    assert ".replace('#'" not in script
    assert "[descriptor, descriptor.parent].find" in script


def test_gradle_script_hands_its_variables_to_a_test_task_with_its_own_environment() -> None:
    script = (SUPPORT / "lesstests.gradle").read_text()

    # At the start of the task, so that `environment = mapOf(...)` in the build cannot drop them again. That can still
    # happen in taskGraph.whenReady, after projectsEvaluated.
    _, late = script.split("gradle.projectsEvaluated {", 1)
    always = late.split("if (marks) {", 1)[0]
    assert "def ours = System.getenv().findAll { key, value -> key.startsWith('LESSTESTS_') }" in always
    assert "task.doFirst { task.environment(ours) }" in always


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_java_marks_share_the_proxy_clock_and_append_across_forks(tmp_path: Path, java_harness: JavaHarness) -> None:
    harness = tmp_path / "Fork.java"
    harness.write_text(
        """
        package lesstests;
        class Fork {
            public static void main(String[] args) {
                SuiteMark mark = new SuiteMark();
                mark.test = args[0];
                mark.row = "first";
                mark.include(SuiteMark.Outcome.failed);
                mark.include(SuiteMark.Outcome.skipped);
                mark.end = SuiteMark.now();
                mark.write();
            }
        }
        """
    )
    java_harness.compile(harness, tmp_path)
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
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    marks = SuiteJoin.read(path).marks
    assert [mark.test for mark in marks] == tests
    assert [mark.row for mark in marks] == ["first", "first"]
    assert all(mark.outcome == "failed" and before <= mark.start_ns <= mark.end_ns <= after for mark in marks)


def test_a_previous_run_is_never_mixed_with_the_next_one(tmp_path: Path) -> None:
    marks = tmp_path / "marks.jsonl"
    marks.write_text("previous run")
    with pytest.raises(ValueError, match="fresh run folder"):
        Listener("junit").build(tmp_path, None)
    assert marks.read_text() == "previous run"


@pytest.mark.parametrize("runner", ["junit", "testng"])
def test_spring_command_needs_no_proxy_and_keeps_old_exchanges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], runner: str
) -> None:
    def compile_listener(args: list[str], check: bool) -> subprocess.CompletedProcess[str]:
        assert "SpringAgent.java" in [Path(file).name for file in args]
        assert "SpringCalls.java" in [Path(file).name for file in args]
        assert args[args.index("-classpath") + 1] == "spring-core:junit"
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", compile_listener)
    folder = tmp_path / "run folder"
    command = ["watch", "--runner", runner, "--in-process", "--out", str(folder), "--classpath", "spring-core:junit"]
    cli.main(command)
    with ZipFile(folder / "lesstests.jar") as archive:
        assert b"Premain-Class: lesstests.SpringAgent" in archive.read("META-INF/MANIFEST.MF")
        name, service = Listener.SERVICES[runner]
        assert name.encode() in archive.read("META-INF/services/" + service)
    args, gradle = map(shlex.split, capsys.readouterr().out.splitlines())
    assert gradle == [
        f"LESSTESTS_MARKS={folder / 'marks.jsonl'}",
        "./gradlew",
        "-I",
        str(folder / "lesstests.gradle"),
        "test",
        "--rerun-tasks",
        "&&",
        "lesstests_code=0",
        "||",
        "lesstests_code=$?;",
        "(umask",
        "077",
        "&&",
        "echo",
        "$lesstests_code",
        ">",
        str(folder / "build.status"),
        "&&",
        "exit",
        "$lesstests_code)",
    ]
    assert f"LESSTESTS_MARKS={folder / 'marks.jsonl'}" in args
    agent = f'-javaagent:"{folder / "lesstests.jar"}"'
    assert {f"-Dmaven.surefire.debug={agent}", f"-Dmaven.failsafe.debug={agent}"} < set(args)
    assert "argLine" not in " ".join(args)
    exchanges = folder / "exchanges.jsonl"
    exchanges.write_text("previous")
    with pytest.raises(SystemExit):
        cli.main(command)
    assert "fresh run folder" in capsys.readouterr().err
    assert exchanges.read_text() == "previous"


def test_agent_goes_through_arg_line_when_the_pom_has_its_own_debug_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "api").mkdir()
    (tmp_path / "api/pom.xml").write_text("<debugForkedProcess>${debug}</debugForkedProcess>")
    agent = MavenAgent(tmp_path / "run it/lesstests.jar")
    option = f'-javaagent:"{tmp_path / "run it/lesstests.jar"}"'
    assert agent.add(["mvn", "test"]) == ["mvn", "test", f"-DargLine={option}"]
    assert agent.add(["mvn", "-DargLine=-Xmx1g", "test"]) == ["mvn", f"-DargLine=-Xmx1g {option}", "test"]


def _project(root: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> tuple[MavenAgent, str]:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    monkeypatch.chdir(root)
    return MavenAgent(root / "run/lesstests.jar"), f'-javaagent:"{root / "run/lesstests.jar"}"'


def _property(value: str, kind: str = "surefire") -> str:
    return f"<properties><maven.{kind}.debug>{value}</maven.{kind}.debug></properties>"


@pytest.mark.parametrize("kind", ["surefire", "failsafe"])
def test_the_agent_comes_after_the_debug_options_of_the_pom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Requirement: The test JVM keeps the options that the project gives it."""
    pom = f"<project>{_property('-Dapi.mode=test\n  -Xmx300m', kind)}</project>"
    agent, option = _project(tmp_path, monkeypatch, {"pom.xml": pom})
    values = {"surefire": option, "failsafe": option, kind: f"-Dapi.mode=test -Xmx300m {option}"}
    assert agent.add(["mvn"]) == ["mvn", *(f"-Dmaven.{name}.debug={value}" for name, value in values.items())]


@pytest.mark.parametrize("value", ["true", "5005", "false"])
def test_a_debug_property_that_is_no_jvm_option_stops_the_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    agent, _ = _project(tmp_path, monkeypatch, {"pom.xml": _property(value)})
    with pytest.raises(ValueError, match=r"Leave out maven\.surefire\.debug in pom\.xml"):
        agent.add(["mvn", "test"])


OWN = "<configuration><debugForkedProcess>-Dapi.mode=test</debugForkedProcess></configuration>"
MODULES = {"pom.xml": "<modules><module>services</module></modules>"}


@pytest.mark.parametrize(
    ("files", "poms"),
    [
        ({"pom.xml": _property("${debug.options}")}, "pom.xml"),
        ({"pom.xml": _property("-Da=&quot;b c&quot;")}, "pom.xml"),
        ({"pom.xml": f"<profiles><profile>{_property('true')}</profile></profiles>"}, "pom.xml"),
        (
            {"pom.xml": _property("-Xint") + f"<profiles><profile>{_property('-Xmx1g')}</profile></profiles>"},
            "pom.xml",
        ),
        (
            MODULES | {"services/pom.xml": "<module>api</module>", "services/api/pom.xml": _property("-Xint")},
            "services/api/pom.xml",
        ),
        ({"pom.xml": _property("-Xint"), "api/pom.xml": _property("-Xmx1g")}, "api/pom.xml, pom.xml"),
    ],
    ids=["reference", "entity", "profile", "two-values", "deep-property", "two-poms"],
)
def test_an_unclear_debug_property_gives_a_warning_and_never_costs_the_agent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
    poms: str,
) -> None:
    """Requirement: A module with its own `argLine` ignores `-DargLine`, so that is no way out here."""
    agent, option = _project(tmp_path, monkeypatch, files)
    assert agent.add(["mvn"]) == ["mvn", *(f"-Dmaven.{name}.debug={option}" for name in ("surefire", "failsafe"))]
    assert capsys.readouterr().err.splitlines() == [
        f"Warning: The value of maven.surefire.debug in {poms} does not reach the test JVM during this recording."
    ]


@pytest.mark.parametrize(
    "files",
    [
        {"services/pom.xml": "<module>api</module>", "services/api/pom.xml": OWN},
        {"services/pom.xml": "<module>api/other.xml</module>", "services/api/other.xml": OWN},
    ],
    ids=["folder", "named-file"],
)
def test_a_deep_module_with_its_own_debug_option_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
) -> None:
    agent, option = _project(tmp_path, monkeypatch, MODULES | files)
    assert agent.add(["mvn"]) == ["mvn", f"-DargLine={option}"]


ARGUMENTS = "<plugin><configuration><argLine>-Xmx300m</argLine></configuration></plugin>"


@pytest.mark.parametrize(
    ("files", "named"),
    [
        ({"debug/pom.xml": OWN, "own/pom.xml": ARGUMENTS}, "own/pom.xml"),
        ({"pom.xml": ARGUMENTS, "debug/pom.xml": OWN + ARGUMENTS}, "debug/pom.xml, pom.xml"),
        ({"debug/pom.xml": OWN, "own/pom.xml": "<properties><argLine>-Xmx300m</argLine></properties>"}, ""),
        ({"debug/pom.xml": OWN, "own/pom.xml": ARGUMENTS.replace("-Xmx", "@{argLine} -Xmx")}, "own/pom.xml"),
        ({"debug/pom.xml": OWN, "own/pom.xml": ARGUMENTS.replace("-Xmx", "${argLine} -Xmx")}, ""),
        ({"own/pom.xml": ARGUMENTS}, ""),
    ],
    ids=["one-module", "parent-and-module", "property", "late", "early", "no-debug-option"],
)
def test_a_module_that_replaces_our_arg_line_is_named(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
    named: str,
) -> None:
    """Requirement: A recording never misses the requests of a module without a word."""
    agent, _ = _project(tmp_path, monkeypatch, files)
    agent.add(["mvn", "test"])
    warning = (
        f"Warning: A plugin in {named} sets its own argLine, so the test agent may be missing there. "
        "The recording then has no requests of those tests."
    )
    assert capsys.readouterr().err.splitlines() == ([warning] if named else [])


@pytest.mark.parametrize("path", ["", "<relativePath>../base/pom.xml</relativePath>"])
def test_a_module_inherits_the_debug_option_of_a_parent_outside_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    parent = tmp_path / ("base/pom.xml" if path else "pom.xml")
    parent.parent.mkdir(exist_ok=True)
    parent.write_text(OWN)
    pom = f"<project><parent><artifactId>base</artifactId>{path}</parent></project>"
    agent, option = _project(tmp_path / "api", monkeypatch, {"pom.xml": pom})
    assert agent.add(["mvn"]) == ["mvn", f"-DargLine={option}"]


def test_a_comment_or_a_test_project_does_not_change_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {"pom.xml": f"<!-- {_property('true')}\n{OWN} -->", "src/it/demo/pom.xml": OWN, "target/a/pom.xml": OWN}
    agent, option = _project(tmp_path, monkeypatch, files)
    assert agent.add([]) == [f"-Dmaven.{name}.debug={option}" for name in ("surefire", "failsafe")]


@pytest.mark.parametrize("name", [".mvn/maven.config", ".mvn/jvm.config", "MAVEN_ARGS", "MAVEN_OPTS"])
def test_a_debug_option_beside_the_command_stops_the_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    option = "-Dmaven.failsafe.debug=-Xint"
    agent, _ = _project(tmp_path / "api", monkeypatch, {"pom.xml": ""})
    if name.startswith("."):
        # Maven looks for this folder upwards.
        (tmp_path / ".mvn").mkdir()
        (tmp_path / name).write_text(f"-B\n{option}\n")
    else:
        monkeypatch.setenv(name, option)
    with pytest.raises(ValueError, match=rf"Leave out -Dmaven\.failsafe\.debug in {re.escape(name)}"):
        agent.add(["mvn", "test"])


@pytest.mark.parametrize(
    "given", [["-Dmaven.surefire.debug"], ["-Dmaven.failsafe.debug=-Xint"], ["-D", "maven.surefire.debug=true"]]
)
def test_a_debug_option_in_the_command_stops_the_recording(given: list[str], tmp_path: Path) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for(["mvn", "test", *given], "junit", "spring.jar")
    with pytest.raises(ValueError, match=r"Leave out -Dmaven\.\w+\.debug"):
        suite.recording(tmp_path / "run", {}, in_process=True)
    assert not (tmp_path / "run").exists()


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_spring_exchanges_keep_streams_lazy_and_record_each_dispatch_once(
    tmp_path: Path, java_harness: JavaHarness
) -> None:
    harness = tmp_path / "Clients.java"
    harness.write_text(
        r"""
package lesstests;

import java.net.URI;
import java.util.concurrent.CompletableFuture;

public class Clients {
    public Object getRequest() { return this; }
    public Object getResponse() { return this; }
    public String getMethod() { return "POST"; }
    public String getRequestURI() { return "/a"; }
    public String getQueryString() { return "v=%2F"; }
    public int getStatus() { return 201; }
    public byte[] getContentAsByteArray() { return new byte[]{(byte) 255}; }
    public boolean isAsyncStarted() { return async; }
    boolean async = true;

    static class Web {
        final Sink request = new Sink();
        final Sink response = new Sink();
        public Object getMockServerResult() { return null; }
        public String getMethod() { return "GET"; }
        public URI getUrl() { return URI.create("http://localhost/b?x=1"); }
        public Web getStatus() { return this; }
        public int value() { return 200; }
        public byte[] getResponseBodyContent() { throw new AssertionError("Would consume the stream"); }
    }

    static class Sink {
        final Sink content = this;
        final CompletableFuture<byte[]> data = new CompletableFuture<>();
        public Sink getRecorder() { return this; }
        public Sink asMono() { return this; }
        Runnable onSubscribe = () -> {};
        public CompletableFuture<byte[]> toFuture() {
            onSubscribe.run();
            return data;
        }
    }

    public static void main(String[] args) {
        SuiteMark mark = new SuiteMark();
        mark.test = "Api#test";
        Clients mvc = new Clients();
        SpringCalls.mvc(mvc);
        mvc.async = false;
        SpringCalls.mvc(mvc);
        Web web = new Web();
        SpringCalls.web(web);
        web.request.data.complete(null);
        web.response.data.complete("done".getBytes());
        SpringCalls.web(new Web());
        Web partial = new Web();
        SpringCalls.web(partial);
        partial.request.data.complete(null);
        Runnable finish = () -> partial.response.data.complete("prefix".getBytes());
        // The last signal can arrive as the listener subscribes to the saved body.
        partial.response.onSubscribe = SpringCalls.onCancel(finish, partial.response);
        SuiteMark.afterTest = SpringCalls::flush;
        mark.end = SuiteMark.now();
        mark.write();
        SpringCalls.flush();
    }
}
"""
    )
    java_harness.compile(harness, tmp_path)
    path = tmp_path / "marks.jsonl"
    result = subprocess.run(
        ["java", "-cp", tmp_path, "lesstests.Clients"],
        env={**os.environ, "LESSTESTS_MARKS": str(path)},
        capture_output=True,
        check=True,
    )
    assert result.stderr.count(b"incomplete HTTP body") == 2
    join = SuiteJoin.read(path)
    mvc, web, unread, partial = join.run_folder(tmp_path).calls
    assert join.incomplete == 2
    assert (mvc.target, mvc.request_body, mvc.answer_body) == ("/a?v=%2F", b"\xff", b"\xff")
    assert (web.target, web.status, web.answer_body) == ("/b?x=1", 200, b"done")
    assert unread.answer_body == b""
    assert partial.answer_body == b"prefix"


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_missing_cancel_hook_invalidates_the_whole_run(tmp_path: Path) -> None:
    # Feed the actual visitor a constructor whose doOnCancel call has disappeared.
    asm = tmp_path / "org/springframework/asm"
    asm.mkdir(parents=True)
    stubs = {
        "Opcodes": """
            interface Opcodes {
                int ASM9=9, ACC_STATIC=8, ALOAD=25, ARETURN=176, DUP=89, DUP2=92, POP=87, INVOKESTATIC=184;
            }
        """,
        "ClassReader": """
            class ClassReader {
                public ClassReader(byte[] b) {}
                public void accept(ClassVisitor v, int flags) {
                    MethodVisitor m = v.visitMethod(0, "<init>", "()V", null, null);
                    m.visitCode();
                    m.visitMethodInsn(183, "java/lang/Object", "<init>", "()V", false);
                    m.visitInsn(177);
                    v.visitEnd();
                }
            }
        """,
        "ClassWriter": """
            class ClassWriter extends ClassVisitor {
                public static final int COMPUTE_MAXS=1;
                public ClassWriter(ClassReader reader, int flags) { super(9, null); }
                public byte[] toByteArray() { return new byte[0]; }
            }
        """,
        "ClassVisitor": """
            class ClassVisitor {
                public ClassVisitor(int api, ClassVisitor v) {}
                public void visitEnd() {}
                public MethodVisitor visitMethod(int a, String b, String c, String d, String[] e) { return null; }
            }
        """,
        "MethodVisitor": """
            class MethodVisitor {
                public MethodVisitor(int api, MethodVisitor v) {}
                public void visitInsn(int opcode) {}
                public void visitCode() {}
                public void visitVarInsn(int opcode, int index) {}
                public void visitMethodInsn(int opcode, String owner, String method, String desc, boolean itf) {}
            }
        """,
    }
    for name, stub in stubs.items():
        (asm / f"{name}.java").write_text(f"package org.springframework.asm; public {stub.strip()}")
    harness = tmp_path / "Missing.java"
    harness.write_text("""
        package lesstests;
        class Missing {
            public static void main(String[] args) {
                String type = "org/springframework/test/web/reactive/server/WiretapConnector$WiretapRecorder";
                for (int i = 0; i < 2; i++) new SpringAgent().transform(null, type, null, null, new byte[0]);
            }
        }
    """)
    sources = [SUPPORT / name for name in ("SpringAgent.java", "SpringCalls.java", "SuiteMark.java")]
    subprocess.run(["javac", "-d", tmp_path, *asm.glob("*.java"), *sources, harness], check=True)
    marks = tmp_path / "marks.jsonl"
    marks.write_text('{"test":"Api#one","start_ns":1,"end_ns":4,"outcome":"passed"}\n')
    (tmp_path / "exchanges.jsonl").write_text('{"ns":2,"method":"GET","target":"/ok","status":200}\n')
    result = subprocess.run(
        ["java", "-cp", tmp_path, "lesstests.Missing"],
        env={**os.environ, "LESSTESTS_MARKS": str(marks)},
        check=True,
        capture_output=True,
    )
    assert result.stderr.count(b"unsupported client method") == 1
    assert b"doOnCancel" in result.stderr
    with pytest.raises(ValueError, match="unsupported client method"):
        SuiteJoin.read(marks).write(tmp_path)
    assert not (tmp_path / "suite.jsonl").exists()


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_a_crashed_jvm_invalidates_earlier_complete_forks(tmp_path: Path, java_harness: JavaHarness) -> None:
    harness = tmp_path / "Crash.java"
    harness.write_text(r"""
package lesstests;
import java.nio.file.Path;
class Crash {
    public static void main(String[] args) {
        SuiteMark.afterTest = () -> {};
        SuiteMark.begin();
        SuiteMark.append(Path.of("exchanges.jsonl"), "{\"ns\":1,\"error\":\"closed\"}\n");
        SuiteMark mark = new SuiteMark();
        mark.test = args[0];
        mark.end = SuiteMark.now();
        mark.write();
        if (args[0].equals("crash")) Runtime.getRuntime().halt(7);
        SuiteMark.finish();
    }
}
""")
    java_harness.compile(harness, tmp_path)
    path = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(path))
    for name in ("first", "second", "crash", "later"):
        result = subprocess.run(["java", "-cp", tmp_path, "lesstests.Crash", name], cwd=tmp_path, env=env, check=False)
        if name in ("first", "second"):
            assert result.returncode == 0
            if os.name == "posix":
                for status in tmp_path.glob("*.status"):
                    assert status.stat().st_mode & 0o077 == 0
            join = SuiteJoin.read(path)
            join.write(tmp_path)
            assert join.unanswered == (1 if name == "first" else 2)
        else:
            assert result.returncode != 0
            with pytest.raises(ValueError, match="interrupted"):
                SuiteJoin.read(path)
            with pytest.raises(ValueError, match="interrupted"):
                SuiteJoin([]).recording(tmp_path / "exchanges.jsonl")


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_one_fork_cannot_certify_the_log_after_another_fork_was_refused(
    tmp_path: Path, java_harness: JavaHarness
) -> None:
    harness = tmp_path / "Concurrent.java"
    harness.write_text("""
package lesstests;
class Concurrent {
    public static void main(String[] args) throws Exception {
        SuiteMark.begin();
        if (args.length == 0) {
            var other = new ProcessBuilder("java", "-cp", ".", "lesstests.Concurrent", "second").start();
            if (other.waitFor() == 0) throw new AssertionError("Second fork must fail");
        }
        SuiteMark mark = new SuiteMark();
        mark.test = "Api#one";
        mark.end = SuiteMark.now();
        mark.write();
        SuiteMark.finish();
    }
}
""")
    java_harness.compile(harness, tmp_path)
    path = tmp_path / "marks.jsonl"
    subprocess.run(
        ["java", "-cp", ".", "lesstests.Concurrent"],
        cwd=tmp_path,
        env={**os.environ, "LESSTESTS_MARKS": str(path)},
        check=True,
        timeout=30,
    )
    with pytest.raises(ValueError, match="one fork"):
        SuiteJoin.read(path)
