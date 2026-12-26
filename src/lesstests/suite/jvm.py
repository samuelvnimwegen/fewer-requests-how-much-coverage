"""Build a listener from the installed Java sources and the runner's own libraries."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

SUPPORT = Path(__file__).parents[1] / "support"


class Listener:
    """A service provider for the JUnit Platform or TestNG."""

    SERVICES = {
        "junit": ("JUnitMarks", "org.junit.platform.launcher.TestExecutionListener"),
        "testng": ("TestNGMarks", "org.testng.ITestNGListener"),
    }

    def __init__(self, framework: str) -> None:
        """Choose the listener and its service file."""
        self.name, self.service = self.SERVICES[framework]

    def classpath(self) -> str:
        """Find the runner jars after a regular test run.

        Returns:
            A classpath for javac only. The runner supplies its own jars at run time.

        Raises:
            ValueError: If no runner jars were found.
        """
        group = "org.junit.platform" if self.name == "JUnitMarks" else "org.testng"
        maven = Path.home() / ".m2/repository"
        gradle = Path(os.getenv("GRADLE_USER_HOME", Path.home() / ".gradle")) / "caches/modules-2/files-2.1"
        jars = sorted([*(maven / group.replace(".", "/")).glob("*/*/*.jar"), *(gradle / group).glob("*/*/*/*.jar")])
        jars = [jar for jar in jars if not jar.name.endswith(("-sources.jar", "-javadoc.jar"))]
        if self.name == "TestNGMarks":
            jars = [jar for jar in jars if not jar.name.startswith("testng-6.")]
        if not jars:
            raise ValueError(f"No {group} jars found. Run your suite first or give --classpath.")
        if self.name == "JUnitMarks":
            jars.extend(maven.glob("org/apiguardian/apiguardian-api/*/*.jar"))
            jars.extend(gradle.glob("org.apiguardian/apiguardian-api/*/*/*.jar"))
        return os.pathsep.join(map(str, jars))

    def build(self, folder: Path, classpath: str | None) -> None:
        """Compile a listener and package it for service loading.

        Raises:
            ValueError: If the folder already holds marks or the compiler failed.
        """
        if (folder / "marks.jsonl").exists():
            raise ValueError("The listener appends to marks.jsonl. Use a fresh run folder.")
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory() as temporary:
            result = subprocess.run(
                [
                    "javac",
                    "--release",
                    "11",
                    "-proc:none",
                    "-classpath",
                    classpath or self.classpath(),
                    "-d",
                    temporary,
                    SUPPORT / "SuiteMark.java",
                    SUPPORT / f"{self.name}.java",
                ],
                check=False,
            )
            if result.returncode:
                raise ValueError("Cannot compile the listener. Check javac and --classpath for your runner.")
            with ZipFile(folder / "lesstests.jar", "w") as jar:
                for file in Path(temporary).rglob("*.class"):
                    jar.write(file, file.relative_to(temporary))
                jar.writestr(f"META-INF/services/{self.service}", f"lesstests.{self.name}\n")
        shutil.copyfile(SUPPORT / "lesstests.gradle", folder / "lesstests.gradle")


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
