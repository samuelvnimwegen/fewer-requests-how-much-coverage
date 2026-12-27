"""Build a listener from the installed Java sources and the runner's own libraries."""

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar
from zipfile import ZipFile

from lesstests.privacy import private_file

SUPPORT = Path(__file__).parents[1] / "support"
SERIAL = ("-DforkCount=1", "-Djunit.jupiter.execution.parallel.enabled=false")


class Listener:
    """A service provider for the JUnit Platform or TestNG, or an agent for ScalaTest."""

    SERVICES = {
        "junit": ("JUnitMarks", "org.junit.platform.launcher.TestExecutionListener"),
        "testng": ("TestNGMarks", "org.testng.ITestNGListener"),
        "scalatest": ("ScalaCalls", ""),
    }
    AGENTS: ClassVar[dict[str, tuple[str, ...]]] = {
        "": (),
        "spring": ("SpringAgent", "SpringCalls"),
        "ktor": ("KtorAgent", "SpringCalls", "KtorCalls"),
        "scalatest": ("ScalaAgent", "SpringCalls"),
    }

    VINTAGE: ClassVar[str] = (
        "A JUnit 4 suite needs junit-vintage-engine, and useJUnitPlatform() in Gradle. See docs/jvm.md#use-a-proxy."
    )

    # The compiler jar that holds ASM and the package it has there. These test JVMs have no ASM of their own.
    COMPILERS: ClassVar[dict[str, tuple[str, str, str]]] = {
        "ktor": ("Kotlin", r"kotlin-compiler(-embeddable)?-[\d.]+\.jar", "org/jetbrains/org/objectweb/asm"),
        "scalatest": ("Scala", r"scala-(compiler|asm)-[\d.]+(-scala-\d+)?\.jar", "scala/tools/asm"),
    }

    def __init__(self, framework: str) -> None:
        """Choose the listener and its service file."""
        self.name, self.service = self.SERVICES[framework]

    def classpath(self, client: str = "") -> str:
        """Find the runner jars after a regular test run.

        Returns:
            A classpath for javac only. The runner supplies its own jars at run time.

        Raises:
            ValueError: If no runner jars were found.
        """
        if self.name == "ScalaCalls":
            cache = Path(os.getenv("COURSIER_CACHE", Path.home() / ".cache/coursier/v1"))
            return os.pathsep.join(map(str, cache.glob("**/org/scala-lang/**/scala-*.jar")))
        group = "org.junit.platform" if self.name == "JUnitMarks" else "org.testng"
        maven = Path.home() / ".m2/repository"
        gradle = Path(os.getenv("GRADLE_USER_HOME", Path.home() / ".gradle")) / "caches/modules-2/files-2.1"
        jars = sorted([*(maven / group.replace(".", "/")).glob("*/*/*.jar"), *(gradle / group).glob("*/*/*/*.jar")])
        jars = [jar for jar in jars if not jar.name.endswith(("-sources.jar", "-javadoc.jar"))]
        if self.name == "TestNGMarks":
            jars = [jar for jar in jars if not jar.name.startswith("testng-6.")]
        if not jars:
            hint = f"No {group} jars found. Run your suite first or give --classpath."
            if self.name == "JUnitMarks":
                hint += f" {self.VINTAGE}"
            raise ValueError(hint)
        if self.name == "JUnitMarks":
            jars.extend(maven.glob("org/apiguardian/apiguardian-api/*/*.jar"))
            jars.extend(gradle.glob("org.apiguardian/apiguardian-api/*/*/*.jar"))
        if client == "ktor":
            jars.extend(maven.glob("org/jetbrains/kotlin/kotlin-compiler*/*/*.jar"))
            jars.extend(gradle.glob("org.jetbrains.kotlin/kotlin-compiler*/*/*/*.jar"))
        if client == "spring":
            core = [*(maven / "org/springframework/spring-core").glob("*/*.jar")]
            core.extend((gradle / "org.springframework/spring-core").glob("*/*/*.jar"))
            jars.extend(jar for jar in core if not jar.name.endswith(("-sources.jar", "-javadoc.jar")))
        return os.pathsep.join(map(str, jars))

    def build(self, folder: Path, classpath: str | None, *, daily: bool = False, client: str = "") -> None:
        """Compile a listener and package it for service loading.

        Raises:
            ValueError: If the folder already holds marks or the compiler failed.
        """
        if (folder / "marks.jsonl").exists():
            raise ValueError("The listener appends to marks.jsonl. Use a fresh run folder.")
        if client and (folder / "exchanges.jsonl").exists():
            raise ValueError("The recorder appends to exchanges.jsonl. Use a fresh run folder.")
        folder.mkdir(parents=True, exist_ok=True)
        kind = client if self.service else "scalatest"
        names = self.AGENTS[kind]
        classpath = classpath or self.classpath(client)
        with TemporaryDirectory() as temporary:
            if kind in self.COMPILERS:
                self._extract_asm(kind, classpath, Path(temporary))
            result = subprocess.run(
                [
                    "javac",
                    "--release",
                    "11",
                    "-proc:none",
                    "-classpath",
                    classpath,
                    "-d",
                    temporary,
                    *(SUPPORT / f"{name}.java" for name in names),
                    SUPPORT / "SuiteMark.java",
                    SUPPORT / f"{self.name}.java",
                ],
                check=False,
            )
            if result.returncode:
                raise ValueError("Cannot compile the listener. Check javac and --classpath for your runner.")
            with ZipFile(folder / "lesstests.jar", "w") as jar:
                if names:
                    manifest = f"Manifest-Version: 1.0\nPremain-Class: lesstests.{names[0]}\n\n"
                    jar.writestr("META-INF/MANIFEST.MF", manifest)
                for file in Path(temporary).rglob("*.class"):
                    jar.write(file, file.relative_to(temporary))
                services = f"lesstests.{self.name}\n"
                if daily:
                    if self.name == "JUnitMarks":
                        jar.writestr(
                            "META-INF/services/org.junit.platform.launcher.PostDiscoveryFilter",
                            "lesstests.JUnitMarks$Daily\n",
                        )
                    else:
                        services += "lesstests.TestNGMarks$Daily\n"
                if self.service:
                    jar.writestr(f"META-INF/services/{self.service}", services)
        if client:
            private_file(folder / "exchanges.jsonl", exclusive=True).close()
        shutil.copyfile(SUPPORT / "lesstests.gradle", folder / "lesstests.gradle")

    def _extract_asm(self, kind: str, classpath: str, folder: Path) -> None:
        """Take ASM from the newest compiler.

        Raises:
            ValueError: If the classpath holds no such compiler.
        """
        language, name, package = self.COMPILERS[kind]
        jars = [Path(entry) for entry in classpath.split(os.pathsep) if re.fullmatch(name, Path(entry).name)]
        if not jars:
            raise ValueError(f"No {language} compiler jar found. Run your suite first or add it to --classpath.")
        with ZipFile(max(jars, key=lambda path: [int(part) for part in re.findall(r"\d+", path.name)])) as compiler:
            asm = re.compile(rf"{package}/[^/]+\.class")
            compiler.extractall(folder, filter(asm.fullmatch, compiler.namelist()))


class MavenAgent:
    """Load the agent in the test JVM of Surefire and Failsafe.

    Maven ignores `-DargLine` if the pom has its own `argLine` in a plugin, and drops an `argLine` property for it.
    The debug options come on top of both.
    """

    _options = ("-Dmaven.surefire.debug", "-Dmaven.failsafe.debug")

    def __init__(self, jar: Path) -> None:
        """Quote the path, since Maven splits the value at each space."""
        self._agent = f'-javaagent:"{jar}"'

    @staticmethod
    def _debugs() -> bool:
        """Look for a pom that sets the debug option, since Maven then ignores the command line.

        Returns:
            True if a pom here or one folder down sets it.
        """
        poms = [path for path in (Path("pom.xml"), *Path().glob("*/pom.xml")) if path.is_file()]
        return any("<debugForkedProcess>" in path.read_text("utf-8", errors="replace") for path in poms)

    def add(self, command: list[str]) -> list[str]:
        """Add the agent and keep the other options.

        Returns:
            The Maven command.

        Raises:
            ValueError: If the command has a debug option of its own.
        """
        if used := next((name for name in self._options if any(name[2:] in arg for arg in command)), None):
            raise ValueError(f"Leave out {used}. The recording needs it to load the test agent.")
        if not self._debugs():
            return [*command, *(f"{name}={self._agent}" for name in self._options)]
        merged = [f"{arg} {self._agent}" if arg.startswith("-DargLine=") else arg for arg in command]
        return merged if merged != command else [*command, f"-DargLine={self._agent}"]


class JUnitProbe:
    """Prepare a command that runs one compiled JUnit method in a fresh JVM."""

    @staticmethod
    def command(classpath: str, cwd: Path | None, output: Path) -> str:
        """Compile the existing launcher once against the project's own JUnit libraries.

        Returns:
            The shell command for the ordinary repair runner.

        Raises:
            ValueError: If the classpath is empty or contains a command placeholder.
        """
        from lesstests.subject.java import JavaHelpers, JUnitLauncher

        base = (cwd or Path.cwd()).absolute()
        paths = os.pathsep.join(str(base / entry) for entry in classpath.split(os.pathsep))
        helpers = JavaHelpers(JUnitLauncher.HELPERS, output.resolve())
        runtime = helpers.first_on(paths)
        if not classpath or any(mark in runtime for mark in ("{file}", "{tests}", "{report}", "{reports}")):
            raise ValueError("Give --junit-classpath a test classpath without command placeholders.")
        helpers.compile("javac", paths)
        java = shlex.join(["java", "-cp", runtime, JUnitLauncher.MAIN, "probe"])
        return java + " {tests} {report}"
