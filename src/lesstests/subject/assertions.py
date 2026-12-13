"""Records the assertions of a Java test in order, with a Java agent in the test JVM, and reads them back."""

import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from lesstests.subject.java import CompileError, JvmSettings


class AssertionAgent:
    """Builds the `AssertionTrace` agent jar, which needs Byte Buddy from a local Maven or Gradle cache."""

    SOURCE = Path(__file__).parents[1] / "support" / "AssertionTrace.java"
    MAIN = "lesstests.AssertionTrace"
    CACHES = (
        Path.home() / ".m2" / "repository" / "net" / "bytebuddy" / "byte-buddy",
        Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1" / "net.bytebuddy" / "byte-buddy",
    )

    def __init__(self, jar: Path) -> None:
        """Point at a built agent jar."""
        self.jar = jar

    @classmethod
    def byte_buddy(cls, caches: Iterable[Path] = CACHES) -> Path:
        """Find the newest Byte Buddy jar in the caches.

        Returns:
            The jar.

        Raises:
            FileNotFoundError: If no cache holds one.
        """
        jars = [jar for cache in caches if cache.is_dir() for jar in cache.rglob("byte-buddy-[0-9]*.jar")]
        jars = [jar for jar in jars if not jar.name.endswith(("-sources.jar", "-javadoc.jar"))]
        if not jars:
            raise FileNotFoundError("No byte-buddy jar in the Maven or Gradle cache")
        return max(
            jars, key=lambda jar: tuple(int(part) for part in jar.stem.split("-")[-1].split(".") if part.isdigit())
        )

    @classmethod
    def build(cls, folder: Path, byte_buddy: Path | None = None) -> Self:
        """Compile the agent and pack it with a manifest that names Byte Buddy by its absolute path.

        Returns:
            The agent.

        Raises:
            CompileError: If javac or jar fails.
        """
        library = (byte_buddy or cls.byte_buddy()).resolve()
        classes = folder / "classes"
        if classes.exists():
            shutil.rmtree(classes)
        classes.mkdir(parents=True)
        manifest = folder / "MANIFEST.MF"
        manifest.write_text(f"Premain-Class: {cls.MAIN}\nClass-Path: {library.as_uri()}\n", encoding="utf-8")
        jar = folder / "assertion-trace.jar"
        for command in (
            ["javac", "-d", str(classes), "-cp", str(library), str(cls.SOURCE)],
            ["jar", "cfm", str(jar), str(manifest), "-C", str(classes), "."],
        ):
            result = subprocess.run(command, capture_output=True, text=True, errors="replace")
            if result.returncode != 0:
                raise CompileError(f"{command[0]} failed on the assertion agent:\n{result.stderr[-4000:]}")
        return cls(jar.resolve())

    def settings(self, trace: Path, packages: tuple[str, ...] = ()) -> JvmSettings:
        """Load the agent into every test JVM through `JAVA_TOOL_OPTIONS`, writing its trace to one file.

        `packages` limits where the agent looks for test and setup methods, like `("generations.",)`.

        Returns:
            The settings to merge into the runner's.
        """
        options = f"-javaagent:{self.jar} -Dlesstests.assertions={trace.resolve()}"
        if packages:
            options += f" -Dlesstests.assertions.packages={','.join(packages)}"
        return JvmSettings(public_env={"JAVA_TOOL_OPTIONS": options})


@dataclass(frozen=True, slots=True)
class AssertionTrace:
    """The lines the agent wrote for one test run.

    `checks` holds each assertion as site, method and result, up to the end that ended the run. `terminal` names
    that end: `assertion` with the failed check, `other` with the exception and its site, or None.
    """

    lines: tuple[str, ...]

    @classmethod
    def read(cls, path: Path) -> Self:
        """Read a trace file. A missing file gives an empty trace.

        Returns:
            The trace.
        """
        text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        return cls(tuple(line for line in text.splitlines() if line))

    @property
    def observed(self) -> bool:
        """Whether the agent saw any test or setup method begin."""
        return any(line.startswith("begin\t") for line in self.lines)

    def _end(self) -> int | None:
        return next(
            (index for index, line in enumerate(self.lines) if line.startswith("end\t") and "\tthrow\t" in line),
            None,
        )

    @property
    def checks(self) -> tuple[str, ...]:
        """Each assertion up to the end by an exception, or every assertion when no method threw."""
        end = self._end()
        lines = self.lines if end is None else self.lines[:end]
        return tuple("\t".join(line.split("\t")[1:4]) for line in lines if line.startswith("assert\t"))

    @property
    def terminal(self) -> str | None:
        """The end by an exception that ended the run, None when no method threw."""
        end = self._end()
        if end is None:
            return None
        parts = self.lines[end].split("\t")
        if parts[-1] == "assertion":
            failed = [line for line in self.lines[:end] if line.startswith("assert\t") and "\tfail\t" in line]
            if failed:
                return "assertion\t" + "\t".join(failed[-1].split("\t")[1:3])
        return f"other\t{parts[3]}\t{parts[4]}"

    def same_checks(self, other: "AssertionTrace") -> bool:
        """Compare the checks and the end of two runs. Failure messages are not compared.

        Returns:
            True when both made the same checks with the same results and ended the same way.
        """
        return self.checks == other.checks and self.terminal == other.terminal
