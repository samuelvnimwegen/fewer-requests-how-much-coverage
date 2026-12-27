import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from java_harness import JavaHarness

from lesstests.suite.daily_jvm import DailyJvm
from lesstests.suite.daily_plan import DailyPlan

pytestmark = pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")

ANNOTATION = """package org.junit.{};
import java.lang.annotation.*;
@Retention(RetentionPolicy.RUNTIME) public @interface {} {{ {} }}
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


class Project:
    """Compiled test classes in the folders of Maven or Gradle."""

    def __init__(self, folder: Path, gradle: bool) -> None:
        self.folder, self.gradle = folder, gradle
        self.classes = folder / ("build/classes/java/test" if gradle else "target/test-classes")
        self.resources = folder / "build/resources/test" if gradle else self.classes
        self.tools, self.stubs = folder / "tools", folder / "stubs"

    def build(self, harness: JavaHarness) -> None:
        """Compile the runner, two annotations of JUnit and the test classes."""
        folder = self.folder
        for path in (self.classes, self.resources, self.tools, self.stubs):
            path.mkdir(parents=True, exist_ok=True)
        (folder / "Program.java").write_text(PROGRAM)
        harness.compile(folder / "Program.java", self.tools)
        stubs = {"jupiter.api/Test": "", "platform.suite.api/Suite": "Class<?> value();"}
        for name, body in stubs.items():
            package, _, kind = name.partition("/")
            (folder / f"{kind}.java").write_text(ANNOTATION.format(package, kind, body))
        subprocess.run(["javac", "-d", self.stubs, folder / "Test.java", folder / "Suite.java"], check=True)
        (self.resources / "db").mkdir()
        (self.resources / "db/rows.sql").write_text("select 1")
        (self.resources / "application-test.yml").write_text("a: 1")
        self.compile({})

    def compile(self, changes: dict[str, str]) -> None:
        """Compile the test classes again with other sources."""
        source = self.folder / "source"
        source.mkdir(exist_ok=True)
        for name, text in {**SOURCES, **changes}.items():
            (source / f"{name}.java").write_text("package pets;\n" + text)
        subprocess.run(["javac", "-cp", self.stubs, "-d", self.classes, *source.glob("*.java")], check=True)

    def run(self, marks: Path, **env: str) -> list[dict]:
        """Run three tests in the listener and return its rows."""
        paths = os.pathsep.join(map(str, [self.tools, self.stubs, self.classes, self.resources]))
        env = {**os.environ, "LESSTESTS_MARKS": str(marks), "LESSTESTS_SOURCES": "1", **env}
        subprocess.run(["java", "-cp", paths, "lesstests.Program", KEPT, COPY, INNER], env=env, check=True)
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
        rows = self.run(self.folder / "daily.jsonl", LESSTESTS_OMIT=str(self.folder / "rules"))
        left_out = sum(row.get("outcome") == "omitted" for row in rows)
        assert left_out in (0, 2)
        assert daily._check(self.folder / "daily.jsonl") == 0
        output = capsys.readouterr().out
        assert ("3 ran, 0 left out, 3 new or changed" in output) == (not left_out)
        monkeypatch.chdir(self.classes)
        assert DailyPlan(self.folder / "daily.json").stale(None) == (not left_out), capsys.readouterr().out
        return bool(left_out), output


@pytest.fixture(scope="module", params=[False, True], ids=["maven", "gradle"])
def recorded(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, java_harness: JavaHarness
) -> Project:
    """Compile and record once, since every start of a JVM takes a second."""
    project = Project(tmp_path_factory.mktemp("jvm"), request.param)
    project.build(java_harness)
    project.record()
    return project


@pytest.fixture
def project(recorded: Project, tmp_path: Path) -> Project:
    shutil.copytree(recorded.folder, tmp_path, dirs_exist_ok=True)
    return Project(tmp_path, recorded.gradle)


def test_the_plan_holds_every_file_that_is_no_other_test(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: application code and tests that only a suite lists bring back nothing."""
    names = {f"jvm/pets/{name}.class" for name in ("AllSuite", "Base", "Data", "Deep", "Kit", "Other2Test", "Rows")}
    opened = DailyPlan(project.folder / "daily.json").opened
    assert opened.keys() == names | {"jvm/application-test.yml", "jvm/db/rows.sql"}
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
        assert "All tests run, since " in output
        assert change in output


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
    }
    others = {"target/x/pom.xml", ".m2/x/pom.xml", "node_modules/x/build.gradle", "run/lesstests.gradle", "App.java"}
    for name in settings | others:
        (project.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (project.folder / name).write_text("1")
    for path in project.folder.glob("recorded.jsonl*"):
        path.unlink()
    project.record()
    opened = DailyPlan(project.folder / "daily.json").opened
    assert {name for name in opened if "build file" in name} == {f"jvm/build file {name}" for name in settings}
    for name in others:
        (project.folder / name).write_text("2")
    assert project.daily(monkeypatch, capsys)[0]
    (project.folder / "parent/pom.xml").write_text("2")
    left_out, output = project.daily(monkeypatch, capsys)
    assert not left_out
    assert "All tests run, since build file parent/pom.xml changed." in output


def test_a_change_brings_back_the_tests_of_every_process(
    project: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a build with more modules or forks runs every test and does not stop at the second process."""
    project.compile({"Kit": SOURCES["Kit"].replace("1", "2")})
    assert not project.daily(monkeypatch, capsys)[0]
    rows = project.run(project.folder / "daily.jsonl", LESSTESTS_OMIT=str(project.folder / "rules"))
    assert [row.get("outcome", "changed") for row in rows] == ["changed", *["passed"] * 3] * 2
