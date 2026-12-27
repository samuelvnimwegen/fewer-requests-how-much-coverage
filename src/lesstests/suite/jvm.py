"""Build a listener from the installed Java sources and the runner's own libraries."""

import os
import re
import shlex
import shutil
import subprocess
import sys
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

    _options = ("maven.surefire.debug", "maven.failsafe.debug")

    def __init__(self, jar: Path) -> None:
        """Quote the path, since Maven splits the value at each space."""
        self._agent = f'-javaagent:"{jar}"'

    @staticmethod
    def _poms() -> dict[Path, str]:
        """Read the poms of the project with their modules and local parents, without comments.

        Returns:
            The text per file.
        """
        found: dict[Path, str] = {}
        left = [Path("pom.xml"), *Path().glob("*/pom.xml")]
        while left:
            path = left.pop()
            pom = (path / "pom.xml" if path.is_dir() else path).resolve()
            if pom in found or not pom.is_file():
                continue
            found[pom] = text = re.sub(r"(?s)<!--.*?-->", "", pom.read_text("utf-8", errors="replace"))
            named = re.findall(r"<(?:module|subproject|relativePath)>\s*([^<]+?)\s*<", text)
            if "<parent>" in text and "<relativePath" not in text:
                named.append("../pom.xml")
            left += [pom.parent / name for name in named]
        return found

    def _refuse_own(self, command: list[str]) -> None:
        """Stop when Maven gets one of the options from the user.

        Raises:
            ValueError: If the command, the environment or a Maven file has the option.
        """
        root = next((path for path in (Path.cwd(), *Path.cwd().parents) if (path / ".mvn").is_dir()), Path.cwd())
        places = {"": " ".join(command)} | {f" in {name}": os.getenv(name, "") for name in ("MAVEN_ARGS", "MAVEN_OPTS")}
        for name in (".mvn/maven.config", ".mvn/jvm.config"):
            if (root / name).is_file():
                places[f" in {name}"] = (root / name).read_text("utf-8", errors="replace")
        for place, text in places.items():
            if used := next((name for name in self._options if name in text), None):
                raise ValueError(f"Leave out -D{used}{place}. The recording needs it to load the test agent.")

    @staticmethod
    def _warn_replaced(poms: dict[Path, str]) -> None:
        """Name the poms with an `argLine` in a plugin, since Maven then ignores ours on the command line."""
        # The command line does win from a property, and reaches `${argLine}`. For `@{argLine}` Surefire reads the pom.
        texts = {pom: re.sub(r"(?s)<properties>.*?</properties>", "", text) for pom, text in poms.items()}
        own = re.compile(r"<argLine>(?![^<]*\$\{argLine\})")
        if named := ", ".join(sorted(os.path.relpath(pom) for pom, text in texts.items() if own.search(text))):
            print(
                f"Warning: A plugin in {named} sets its own argLine, so the test agent may be missing there. "
                "The recording then has no requests of those tests.",
                file=sys.stderr,
            )

    def _values(self) -> dict[str, str] | None:
        """Put the agent after the options that the pom gives the test JVM.

        Returns:
            The value per option, or None if a pom makes Maven ignore them.

        Raises:
            ValueError: If the value is no JVM option, such as true, which makes the tests wait for a debugger.
        """
        poms = self._poms()
        if any("<debugForkedProcess>" in text for text in poms.values()):
            self._warn_replaced(poms)
            return None
        values: dict[str, str] = dict.fromkeys(self._options, self._agent)
        for name in self._options:
            pattern = rf"<{re.escape(name)}>([^<]*)<"
            given = {pom: found for pom, text in poms.items() if (found := re.findall(pattern, text))}
            if not given:
                continue
            # A value in a profile or in one module does not count for every run.
            root = Path("pom.xml").resolve()
            own = re.findall(pattern, re.sub(r"(?s)<profiles>.*?</profiles>", "", poms.get(root, "")))
            if given != {root: own[:1]} or re.search(r"[$&]", own[0]):
                named = ", ".join(sorted(os.path.relpath(pom) for pom in given))
                print(
                    f"Warning: The value of {name} in {named} does not reach the test JVM during this recording.",
                    file=sys.stderr,
                )
                continue
            if (value := " ".join(own[0].split())) and not value.startswith("-"):
                raise ValueError(f"Leave out {name} in pom.xml. The recording needs it to load the test agent.")
            values[name] = f"{value} {self._agent}".strip()
        return values

    def add(self, command: list[str]) -> list[str]:
        """Add the agent and keep the other options.

        Returns:
            The Maven command.
        """
        self._refuse_own(command)
        if values := self._values():
            return [*command, *(f"-D{name}={value}" for name, value in values.items())]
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
