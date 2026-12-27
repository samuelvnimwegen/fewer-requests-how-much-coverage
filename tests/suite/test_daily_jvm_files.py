import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from collections.abc import Iterator
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pytest
from java_harness import JavaHarness

from lesstests.suite.daily_jvm import DailyJvm
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles

pytestmark = pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")

ANNOTATION = """package org.junit.{};
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME) public @interface {} {{ {} }}
"""
HOST = """
import java.io.*;
import java.lang.reflect.*;
import java.net.*;
import java.util.*;
import javax.tools.ToolProvider;

class Host {
    @SuppressWarnings("unchecked")
    private static Map<String, String> environment() throws Exception {
        Field view = Class.forName("java.lang.ProcessEnvironment").getDeclaredField("theUnmodifiableEnvironment");
        view.setAccessible(true);
        Field map = view.get(null).getClass().getDeclaredField("m");
        map.setAccessible(true);
        return (Map<String, String>) map.get(view.get(null));
    }

    private static void run(String paths, String[] ids) throws Exception {
        List<URL> urls = new ArrayList<>();
        for (String path : paths.split(File.pathSeparator)) urls.add(new File(path).toURI().toURL());
        System.setProperty("java.class.path", paths);
        // A new loader gives the listener new static fields, as a new process does.
        try (var loader = new URLClassLoader(urls.toArray(URL[]::new), ClassLoader.getPlatformClassLoader())) {
            Thread.currentThread().setContextClassLoader(loader);
            Method main = loader.loadClass("lesstests.Program").getDeclaredMethod("main", String[].class);
            main.setAccessible(true);
            main.invoke(null, (Object) ids);
        }
    }

    public static void main(String[] none) throws Exception {
        var lines = new BufferedReader(new InputStreamReader(System.in));
        for (String line; (line = lines.readLine()) != null;) {
            String[] job = line.split("\\t", -1);
            String[] rest = Arrays.copyOfRange(job, 4, job.length);
            boolean good = true;
            try {
                environment().put("LESSTESTS_MARKS", job[1]);
                environment().put("LESSTESTS_OMIT", job[2]);
                environment().put("LESSTESTS_SOURCES", "1");
                if (job[2].isEmpty()) environment().remove("LESSTESTS_OMIT");
                if (job[0].equals("java")) run(job[3], rest);
                else good = ToolProvider.getSystemJavaCompiler().run(null, null, null, rest) == 0;
            } catch (Throwable error) {
                error.printStackTrace();
                good = false;
            }
            System.out.println(good ? "good" : "bad");
        }
    }
}
"""
KEPT, COPY, INNER = "pets.ApiTest#kept", "pets.ApiTest#copy", "pets.ApiTest$Inner#copy"
PROGRAM = """
package lesstests;
class Program {
    public static void main(String[] ids) {
        // JUnit asks this at discovery, before the test plan starts.
        java.util.List<String> kept = java.util.Arrays.stream(ids).filter(id -> !SuiteMark.omit(id)).toList();
        SuiteMark.begin();
        for (String id : kept) {
            SuiteMark mark = new SuiteMark();
            mark.test = id;
            mark.end = SuiteMark.now();
            mark.write();
        }
        SuiteMark.finish();
    }
}
"""
SOURCES = {
    "ApiTest": """public class ApiTest extends Base {
        @org.junit.jupiter.api.Test void kept() { new Row(); Kit.call(); }
        @org.junit.jupiter.api.Test void copy() { new Other2Test(); }
        @Rows("pets.Data#rows") void rows() {}
        static class Row { int n = 1; }
        class Inner { @org.junit.jupiter.api.Test void copy() {} }
    }""",
    "Base": "abstract class Base { int size() { return 1; } }",
    "Kit": "class Kit { static int call() { return Deep.N() + 1; } }",
    "Deep": "class Deep { static int N() { return 1; } }",
    "Data": "class Data { static int rows() { return 1; } }",
    "Rows": "@interface Rows { String value(); }",
    "Other2Test": "class Other2Test { @org.junit.jupiter.api.Test void a() {} int shared() { return 1; } }",
    "FarTest": "class FarTest { @org.junit.jupiter.api.Test void a() {} }",
    "AllSuite": "@org.junit.platform.suite.api.Suite(FarTest.class) class AllSuite {}",
}


class Jvm:
    """One Java process that compiles and runs for all tests, since each start takes a second or more."""

    def __init__(self, folder: Path) -> None:
        (folder / "Host.java").write_text(HOST)
        opens = [f"--add-opens=java.base/java.{package}=ALL-UNNAMED" for package in ("lang", "util")]
        self.process = subprocess.Popen(
            ["java", *opens, folder / "Host.java"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )

    def _do(self, *fields: object) -> None:
        assert self.process.stdin
        assert self.process.stdout
        print(*fields, sep="\t", file=self.process.stdin, flush=True)
        assert self.process.stdout.readline() == "good\n"

    def compile(self, *args: object) -> None:
        """Run javac."""
        self._do("javac", "", "", "", *args)

    def run(self, marks: Path, rules: object, paths: list[Path], ids: list[str]) -> None:
        """Run the listener with its own environment, class path and static fields."""
        self._do("java", marks, rules, os.pathsep.join(map(str, paths)), *ids)

    def close(self) -> None:
        """Stop the process."""
        self.process.communicate()


class Project:
    """Compiled test classes in the folders of Maven or Gradle."""

    def __init__(self, jvm: Jvm, folder: Path, gradle: bool, package: str = "pets") -> None:
        self.jvm = jvm
        self.folder, self.gradle, self.package = folder, gradle, package
        self.label = "build/classes/java/test" if gradle else "target/test-classes"
        self.paths = list[Path]()
        self.classes = folder / ("build/classes/java/test" if gradle else "target/test-classes")
        self.resources = folder / "build/resources/test" if gradle else self.classes
        self.tools, self.stubs = folder / "tools", folder / ".m2/stubs"

    def build(self, harness: JavaHarness) -> None:
        """Compile the runner, two annotations of JUnit and the test classes."""
        folder = self.folder
        (folder / ("build.gradle" if self.gradle else "pom.xml")).write_text("")
        for path in (self.classes, self.resources, self.tools, self.stubs):
            path.mkdir(parents=True, exist_ok=True)
        (folder / "Program.java").write_text(PROGRAM)
        harness.compile(folder / "Program.java", self.tools)
        stubs = {"jupiter.api/Test": "", "platform.suite.api/Suite": "Class<?> value();"}
        for name, body in stubs.items():
            package, _, kind = name.partition("/")
            (folder / f"{kind}.java").write_text(ANNOTATION.format(package, kind, body))
        self.jvm.compile("-d", self.stubs, folder / "Test.java", folder / "Suite.java")
        (self.resources / "db").mkdir()
        (self.resources / "db/rows.sql").write_text("select 1")
        (self.resources / "application-test.yml").write_text("a: 1")
        self.compile({})

    def compile(self, changes: dict[str, str]) -> None:
        """Compile the test classes again with other sources."""
        source = self.folder / "source"
        source.mkdir(exist_ok=True)
        for name, text in {**SOURCES, **changes}.items():
            text = f"package {self.package};\n" + text.replace("pets.", f"{self.package}.")
            (source / f"{name}.java").write_text(text)
        paths = os.pathsep.join(map(str, [self.stubs, *self.paths]))
        self.jvm.compile("-cp", paths, "-d", self.classes, *source.glob("*.java"))

    def run(self, marks: Path, rules: object = "") -> list[dict]:
        """Run three tests in the listener and return its rows."""
        ids = [test.replace("pets", self.package) for test in (KEPT, COPY, INNER)]
        self.jvm.run(marks, rules, [self.tools, self.stubs, self.classes, self.resources, *self.paths], ids)
        return [json.loads(line) for line in marks.read_text().splitlines()]

    def record(self) -> None:
        """Save a plan that leaves out two tests."""
        rows = self.run(self.folder / "recorded.jsonl")
        plan = {
            "version": 1,
            "recorded": int(time.time()),
            "sources": {row["test"]: row["source"] for row in rows},
            "dropped": {COPY: [KEPT], INNER: [KEPT]},
            "opened": rows[0].get("opened", {}),
        }
        (self.folder / "daily.json").write_text(DailyPlan.encode(plan))

    def daily(self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[bool, str]:
        """Run the plan and check it. Both must agree on whether the tests stay out."""
        daily = DailyJvm(self.folder / "daily.json", "junit")
        plan = daily.plan
        rules = ["\t".join(["", *(part for item in plan.opened.items() for part in item)])]
        rules += ["\t".join(f"{t}\t{plan.sources[t]}" for t in [test, *kept]) for test, kept in plan.dropped.items()]
        (self.folder / "rules").write_text("\n".join(rules) + "\n")
        (self.folder / "daily.jsonl").unlink(missing_ok=True)
        (self.folder / "daily.jsonl.status").unlink(missing_ok=True)
        rows = self.run(self.folder / "daily.jsonl", self.folder / "rules")
        left_out = sum(row.get("outcome") == "omitted" for row in rows)
        assert left_out in (0, 2)
        monkeypatch.chdir(self.folder)
        assert daily._check(self.folder / "daily.jsonl") == 0
        output = capsys.readouterr().out
        assert ("3 ran, 0 left out, 3 new or changed" in output) == (not left_out)
        assert DailyPlan(self.folder / "daily.json").stale(None) == (not left_out)
        reasons, check = output.rpartition("lesstests: ")[0], capsys.readouterr().out
        assert re.sub(" and [0-9]+ others?", "", check.partition("\n")[2]) == reasons.replace(" run, ", " would run, ")
        return bool(left_out), output


@pytest.fixture(scope="module")
def jvm(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Jvm]:
    jvm = Jvm(tmp_path_factory.mktemp("host"))
    yield jvm
    jvm.close()


@pytest.fixture(scope="module", params=[False, True], ids=["maven", "gradle"])
def recorded(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, java_harness: JavaHarness, jvm: Jvm
) -> Project:
    """Compile and record once."""
    project = Project(jvm, tmp_path_factory.mktemp("jvm"), request.param)
    project.build(java_harness)
    project.record()
    return project


@pytest.fixture
def project(recorded: Project, tmp_path: Path) -> Project:
    shutil.copytree(recorded.folder, tmp_path, dirs_exist_ok=True)
    return Project(recorded.jvm, tmp_path, recorded.gradle)


def test_the_plan_holds_every_file_that_is_no_other_test(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: application code and tests that only a suite lists bring back nothing."""
    names = {f"pets/{name}.class" for name in ("AllSuite", "Base", "Data", "Deep", "Kit", "Other2Test", "Rows")}
    opened = DailyPlan(project.folder / "daily.json").opened
    names |= {
        "",
        "application-test.yml",
        "db/rows.sql",
        f"build file {'build.gradle' if project.gradle else 'pom.xml'}",
    }
    assert opened.keys() == {f"jvm/{project.label}//{name}" for name in names}
    project.compile({"FarTest": SOURCES["FarTest"].replace("a()", "b()")})
    main = project.folder / ("build/classes/java/main" if project.gradle else "target/classes")
    main.mkdir(parents=True)
    (main / "App.class").write_text("changed")
    assert project.daily(monkeypatch, capsys)[0]


@pytest.mark.parametrize(
    "change", ["Base", "Kit", "Deep", "Data", "Other2Test", "ApiTest", "New", "rows.sql", "application-test.yml", "new"]
)
def test_a_changed_file_brings_back_the_tests(
    project: Project, change: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a daily run never leaves out a test while a class or resource of the tests has changed."""
    if change in SOURCES:
        project.compile({change: SOURCES[change].replace("1", "2")})
    elif change == "New":
        project.compile({"New": "class New {}"})
    else:
        next(iter(project.resources.rglob(change)), project.resources / change).write_text("changed")
    left_out, output = project.daily(monkeypatch, capsys)
    assert not left_out
    if change != "ApiTest":
        assert f"All tests in {project.label} run, since " in output
        assert change in output


@pytest.mark.parametrize(
    ("text", "named"), [("pets.FarTest$Names # x", True), ('<suite><class name="pets.FarTest"/>', False)]
)
def test_a_resource_can_name_a_class_in_a_test_class(
    project: Project, text: str, named: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: JUnit loads an extension that only a service file names, but a TestNG suite only lists tests."""
    path = project.resources / "META-INF/services/org.junit.jupiter.api.extension.Extension"
    path.parent.mkdir(parents=True)
    path.write_text(text)
    names = {"FarTest": SOURCES["FarTest"][:-1] + "static class Names { int n = 1; } }"}
    project.compile(names)
    (project.folder / "recorded.jsonl").unlink()
    (project.folder / "recorded.jsonl.status").unlink()
    project.record()
    assert project.daily(monkeypatch, capsys)[0]
    project.compile({"FarTest": names["FarTest"].replace("1", "2")})
    assert project.daily(monkeypatch, capsys)[0] != named
    path.write_text(text + " ")
    assert not project.daily(monkeypatch, capsys)[0]


def test_every_build_file_of_the_project_counts(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a property or version in the build can change a test, but outputs and packages change nothing."""
    settings = {
        "pom.xml",
        "parent/pom.xml",
        "build/pom.xml",
        "build.gradle",
        "settings.gradle.kts",
        "gradle.properties",
        "gradle/libs.versions.toml",
        "gradle/init.gradle",
        "buildSrc/src/main/java/build/Rules.java",
        ".mvn/maven.config",
        ".mvn/jvm.config",
        "gradle.lockfile",
        "one/buildscript-gradle.lockfile",
        "gradle/dependency-locks/test.lockfile",
        "versions.properties",
        "gradle/verification-metadata.xml",
    }
    others = {"target/x/pom.xml", ".m2/x/pom.xml", "node_modules/x/build.gradle", "run/lesstests.gradle", "App.java"}
    for name in settings | others:
        (project.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (project.folder / name).write_text("1")
    for path in project.folder.glob("recorded.jsonl*"):
        path.unlink()
    project.record()
    opened = DailyPlan(project.folder / "daily.json").opened
    assert {name for name in opened if "build file" in name} == {
        f"jvm/{project.label}//build file {name}" for name in settings
    }
    for name in others:
        (project.folder / name).write_text("2")
    assert project.daily(monkeypatch, capsys)[0]
    (project.folder / "parent/pom.xml").write_text("2")
    left_out, output = project.daily(monkeypatch, capsys)
    assert not left_out
    assert "run, since build file parent/pom.xml changed." in output


def test_a_process_of_its_own_gives_the_same_rows(project: Project) -> None:
    """Requirement: the shared process of these tests stands for the one that Maven or Gradle starts."""
    marks = project.folder / "own.jsonl"
    paths = os.pathsep.join(map(str, [project.tools, project.stubs, project.classes, project.resources]))
    env = {**os.environ, "LESSTESTS_MARKS": str(marks), "LESSTESTS_SOURCES": "1"}
    subprocess.run(["java", "-cp", paths, "lesstests.Program", KEPT, COPY, INNER], env=env, check=True)
    shared, own = (
        [{**json.loads(line), "start_ns": 0, "end_ns": 0} for line in path.read_text().splitlines()]
        for path in (project.folder / "recorded.jsonl", marks)
    )
    assert shared == own


def test_a_resource_that_the_build_writes_gets_advice(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a build time in a resource brings back all tests each time, so the output says what to do."""
    (project.resources / "info.properties").write_text("time=2")
    left_out, output = project.daily(monkeypatch, capsys)
    assert not left_out
    assert "run, since info.properties changed.\nThe build itself writes info.properties." in output
    assert "in test builds and record again." in output
    source = project.folder / "src/test/resources/info.properties"
    source.parent.mkdir(parents=True)
    source.write_text("time=2")
    assert "The build itself" not in project.daily(monkeypatch, capsys)[1]


def test_a_change_brings_back_the_tests_of_every_process(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a build with more modules or forks runs every test and does not stop at the second process."""
    project.compile({"Kit": SOURCES["Kit"].replace("1", "2")})
    assert not project.daily(monkeypatch, capsys)[0]
    rows = project.run(project.folder / "daily.jsonl", project.folder / "rules")
    assert [row.get("outcome", "changed") for row in rows] == ["changed", *["passed"] * 3] * 2


class Build:
    """Two modules with one plan. The second one can use files of the first."""

    def __init__(self, folder: Path, recorded: Project) -> None:
        self.folder, gradle = folder, recorded.gradle
        self.one = Project(recorded.jvm, folder / "one", gradle)
        self.two = Project(recorded.jvm, folder / "two", gradle, "shop")
        for module in (self.one, self.two):
            shutil.copytree(recorded.folder, module.folder)
        shutil.rmtree(self.two.classes / "pets")
        self.two.compile({})
        (folder / ("settings.gradle" if gradle else "pom.xml")).write_text("")

    def run(self, name: str, rules: object = "") -> list[dict]:
        """Run the modules after each other, as Maven and Gradle do."""
        marks = self.folder / name
        for path in (marks, marks.with_name(f"{name}.status")):
            path.unlink(missing_ok=True)
        self.one.run(marks, rules)
        return self.two.run(marks, rules)

    def record(self, owner: str = KEPT.replace("pets", "shop")) -> None:
        """Save one plan for both modules. The owner covers the tests that the second one leaves out."""
        rows = self.run("recorded.jsonl")
        opened = dict[str, str]()
        for row in rows:
            OpenedFiles.merge(opened, row.get("opened", {}))
        sources = {row["test"]: row["source"] for row in rows}
        dropped = {test: [KEPT] for test in (COPY, INNER)}
        dropped |= {test.replace("pets", "shop"): [owner] for test in dropped}
        plan = {"version": 1, "recorded": int(time.time()), "sources": sources, "dropped": dropped, "opened": opened}
        (self.folder / "daily.json").write_text(DailyPlan.encode(plan))

    def back(self, monkeypatch: pytest.MonkeyPatch) -> set[str]:
        """Give the packages whose tests all run. The run and the check must agree."""
        daily = DailyJvm(self.folder / "daily.json", "junit")
        plan = daily.plan
        rules = ["\t".join(["", *(part for item in plan.opened.items() for part in item)])]
        rules += ["\t".join(f"{t}\t{plan.sources[t]}" for t in [test, *kept]) for test, kept in plan.dropped.items()]
        (self.folder / "rules").write_text("\n".join(rules) + "\n")
        rows = self.run("daily.jsonl", self.folder / "rules")
        assert daily._check(self.folder / "daily.jsonl") == 0
        out = {row["test"].partition(".")[0] for row in rows if row.get("outcome") == "omitted"}
        monkeypatch.chdir(self.folder)
        with redirect_stdout(StringIO()) as text:
            assert plan.stale(None) == (len(out) < 2)
        print(text.getvalue())
        assert f" {4 - 2 * len(out)} of 4 (" in text.getvalue()
        assert bool(plan.edited(self.folder)) == (len(out) < 2)
        return {"pets", "shop"} - out


@pytest.fixture
def build(recorded: Project, tmp_path: Path) -> Build:
    return Build(tmp_path, recorded)


def test_a_module_brings_back_only_its_own_tests(
    build: Build, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a helper or resource counts for the module that holds it."""
    build.record()
    assert not build.back(monkeypatch)
    build.one.compile({"Kit": SOURCES["Kit"].replace("1", "2")})
    capsys.readouterr()
    assert build.back(monkeypatch) == {"pets"}
    output = capsys.readouterr().out
    assert f"All tests in one/{build.one.label} run, since pets/Kit.class changed." in output
    assert f"All tests in one/{build.one.label} would run, since pets/Kit.class changed." in output
    (build.one.resources / "new.json").write_text("[]")
    (build.one.resources / "old.json").write_text("[]")
    DailyPlan(build.folder / "daily.json").stale(None)
    assert f"in one/{build.one.label} would run, since new.json and 2 others changed.\n" in capsys.readouterr().out
    for name in ("new.json", "old.json"):
        (build.one.resources / name).unlink()
    build.one.compile({})
    (build.two.resources / "new.json").write_text("[]")
    assert build.back(monkeypatch) == {"shop"}


def test_a_build_file_brings_back_the_tests_of_every_module(build: Build, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: the settings of the build count, but not a copy in an output, package or run folder."""
    build.record()
    for name in ("two/target/classes/META-INF/maven/x/pom.xml", ".m2/junit/pom.xml", "run/lesstests.gradle"):
        (build.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (build.folder / name).write_text("new")
    assert not build.back(monkeypatch)
    for name in ("parent/pom.xml", "gradle/libs.versions.toml", "two/build.gradle.kts", "build/pom.xml"):
        path = build.folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("new")
        assert build.back(monkeypatch) == {"pets", "shop"}
        path.unlink()


def test_a_covering_test_in_another_module_must_have_passed(build: Build, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: such a test only stays out after its covering test passed unchanged in the same build."""
    build.record(owner=KEPT)
    assert not build.back(monkeypatch)
    build.one.compile({"Kit": SOURCES["Kit"].replace("1", "2")})
    assert build.back(monkeypatch) == {"pets", "shop"}
    build.one.run = lambda marks, rules="": []
    assert build.back(monkeypatch) == {"pets", "shop"}


def _jar(folder: Path, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as jar:
        # Each build of a jar has another manifest.
        jar.writestr("META-INF/MANIFEST.MF", str(time.time_ns()))
        for file in folder.rglob("*"):
            jar.write(file, file.relative_to(folder).as_posix())


@pytest.mark.parametrize("place", ["folder", "one/target/one-1-tests.jar", "one/build/libs/one-test-fixtures.jar"])
def test_a_module_can_use_the_test_classes_of_another(
    build: Build, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: a helper from a test jar, test fixtures or the test folder of another module counts for both."""
    jar = build.folder / place
    build.two.paths = [build.one.classes if place == "folder" else jar]
    pack = (lambda: None) if place == "folder" else lambda: _jar(build.one.classes, jar)
    pack()
    build.record()
    pack()
    assert not build.back(monkeypatch)
    build.one.compile({"FarTest": SOURCES["FarTest"].replace("a()", "b()")})
    pack()
    assert not build.back(monkeypatch)
    build.one.compile({"Deep": SOURCES["Deep"].replace("1", "2")})
    pack()
    assert build.back(monkeypatch) == {"pets", "shop"}


@pytest.mark.parametrize(("library", "back"), [("Test", {"shop"}), ("Deprecated", set[str]())])
def test_a_module_with_helpers_as_normal_classes(
    build: Build, library: str, back: set[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: the classes of another module count if one of them names a test library, and else not."""
    main = build.folder / "kit/target/classes"
    main.mkdir(parents=True)
    source = build.folder / "Client.java"

    def compile(size: int) -> None:
        name = "org.junit.jupiter.api.Test" if library == "Test" else library
        source.write_text(f"public class Client {{ @{name} void a() {{}} int size() {{ return {size}; }} }}")
        (main / "users.json").write_text(f"[{size}]")
        build.two.jvm.compile("-cp", build.two.stubs, "-d", main, source)

    compile(1)
    build.two.paths = [main]
    build.record()
    assert not build.back(monkeypatch)
    compile(2)
    assert build.back(monkeypatch) == back


def test_an_unknown_class_path_leaves_out_nothing(build: Build, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: if the process does not show which test classes it uses, every test of the module runs."""
    paths = [build.two.tools, build.two.stubs, build.two.classes, build.two.resources]
    jar = build.folder / "paths.jar"
    with zipfile.ZipFile(jar, "w") as file:
        lines = "".join(f" {path.as_uri()}/ \n" for path in paths)
        file.writestr("META-INF/MANIFEST.MF", f"Manifest-Version: 1.0\nClass-Path: \n{lines}\n")
    env = {**os.environ, "LESSTESTS_MARKS": str(build.folder / "marks"), "LESSTESTS_SOURCES": "1"}
    subprocess.run(["java", "-cp", jar, "lesstests.Program", COPY.replace("pets", "shop")], env=env, check=True)
    row = json.loads((build.folder / "marks").read_text())
    assert row["opened"] == {f"jvm/two/{build.two.label}// unreadable": "0" * 64}


POM = "<project><build><plugin>{}</plugin></build></project>"


def _name(project: Project, name: str, text: str) -> None:
    """Let the build file name a file and record again."""
    script = POM.format(f"<file>\n  {name}\n</file>") if not project.gradle else f"test {{ jvmArgs file('{name}') }}"
    (project.folder / ("build.gradle" if project.gradle else "pom.xml")).write_text(script)
    path = project.folder / text
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("1")
    for log in project.folder.glob("recorded.jsonl*"):
        log.unlink()
    project.record()


@pytest.mark.parametrize(
    ("name", "file"),
    [
        ("config/test.properties", "config/test.properties"),
        ("testng.xml", "testng.xml"),
        ("./config/some file", "config/some file"),
        ("config/../fixtures/pets.json", "fixtures/pets.json"),
        ("${project.basedir}/fixtures/pets.json", "fixtures/pets.json"),
        ("$rootDir/.config/pets.json", ".config/pets.json"),
        ("${projectDir}/fixtures/pets.json", "fixtures/pets.json"),
        ("src/test/resources/pets.json", "src/test/resources/pets.json"),
    ],
)
def test_a_file_that_the_build_names_counts(
    project: Project, name: str, file: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: the build can hand a file to the tests, and a plan holds its content."""
    _name(project, name, file)
    assert project.daily(monkeypatch, capsys)[0]
    (project.folder / file).write_text("2")
    left_out, output = project.daily(monkeypatch, capsys)
    assert not left_out
    assert f"run, since build file {file} changed." in output
    (project.folder / file).unlink()
    assert not project.daily(monkeypatch, capsys)[0]


@pytest.mark.parametrize(
    ("name", "file"),
    [
        ("config", "config/pets.json"),
        ("${folder}/pets.json", "config/pets.json"),
        ("config/*.json", "config/pets.json"),
        ("target/pets.json", "target/pets.json"),
        ("build/tmp/pets.json", "build/tmp/pets.json"),
        (".git/HEAD", ".git/HEAD"),
        ("$rootDir/.idea/workspace.xml", ".idea/workspace.xml"),
        ("config/gone.json", "config/pets.json"),
        ("../outside.json", "../outside.json"),
        ("bad\0name", "config/pets.json"),
        ("x" * 400, "config/pets.json"),
    ],
)
def test_other_names_in_the_build_add_nothing(
    project: Project, name: str, file: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a folder, an unknown placeholder, an output and a file outside the project change nothing."""
    _name(project, name, file)
    script = "build.gradle" if project.gradle else "pom.xml"
    opened = DailyPlan(project.folder / "daily.json").opened
    assert [item for item in opened if "build file" in item] == [f"jvm/{project.label}//build file {script}"]
    (project.folder / file).write_text("2")
    assert project.daily(monkeypatch, capsys)[0]


def test_a_module_can_name_a_file_of_the_folder_above(build: Build, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: a name with ../ counts as long as the file is inside the project."""
    script = build.one.folder / ("build.gradle" if build.one.gradle else "pom.xml")
    script.write_text("x file('../shared/pets.json')" if build.one.gradle else "<x>../shared/pets.json</x>")
    path = build.folder / "shared/pets.json"
    path.parent.mkdir()
    path.write_text("1")
    build.record()
    assert not build.back(monkeypatch)
    path.write_text("2")
    assert build.back(monkeypatch) == {"pets", "shop"}


def test_an_older_plan_without_the_named_files_leaves_out_nothing(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a plan from before this rule still loads, but it cannot keep a test out."""
    _name(project, "config/test.properties", "config/test.properties")
    path = project.folder / "daily.json"
    plan = json.loads(path.read_text())
    plan["opened"] = {name: digest for name, digest in plan["opened"].items() if "test.properties" not in name}
    path.write_text(DailyPlan.encode(plan))
    left_out, output = project.daily(monkeypatch, capsys)
    assert not left_out
    assert "build file config/test.properties" in output


def test_a_name_in_a_parent_counts_for_the_folder_of_each_module(build: Build, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: Maven and Gradle can look for a name of the parent in the folder of the module."""
    parent = build.folder / ("settings.gradle" if build.one.gradle else "pom.xml")
    parent.write_text("subprojects { test { x file('config/a.txt') } }" if build.one.gradle else "<x>config/a.txt</x>")
    # A Gradle module needs no build file of its own.
    if build.two.gradle:
        (build.two.folder / "build.gradle").unlink()
    (build.two.folder / "src/test/java").mkdir(parents=True)
    path = build.two.folder / "config/a.txt"
    path.parent.mkdir()
    path.write_text("1")
    build.record()
    assert not build.back(monkeypatch)
    path.write_text("2")
    assert build.back(monkeypatch) == {"shop"}


@pytest.mark.parametrize("language", ["java", "kotlin", "groovy"])
def test_a_data_file_next_to_the_test_sources_counts(
    build: Build, language: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: no build copies such a file, but a test can read it by its path."""
    folder = build.one.folder / "src/test" / language / "data"
    folder.mkdir(parents=True)
    for name in ("pets.json", "A.java", "A.kt", "A.groovy", ".DS_Store", "pets.json~"):
        (folder / name).write_text("1")
    (folder / "gone.json").symlink_to("nowhere.json")
    (build.folder / "far").mkdir()
    (build.folder / "far/linked.json").write_text("1")
    (folder / "far").symlink_to(build.folder / "far")
    build.record()
    opened = DailyPlan(build.folder / "daily.json").opened
    place = f"jvm/one/{build.one.label}//src/test/{language}/data"
    assert {name for name in opened if "src/test" in name} == {f"{place}/pets.json", f"{place}/far/linked.json"}
    for name in ("A.java", "A.kt", "A.groovy", ".DS_Store", "pets.json~"):
        (folder / name).write_text("2")
    assert not build.back(monkeypatch)
    for path in (folder / "pets.json", build.folder / "far/linked.json"):
        path.write_text("2")
        capsys.readouterr()
        assert build.back(monkeypatch) == {"pets"}
        name = "pets.json" if path.parent == folder else "far/linked.json"
        assert f"src/test/{language}/data/{name} changed" in capsys.readouterr().out
        path.write_text("1")
    (folder / "new.csv").write_text("1")
    assert build.back(monkeypatch) == {"pets"}
