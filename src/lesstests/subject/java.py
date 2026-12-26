"""The Java side of a suite: its tests, the compiled copy of its project and the JVM that runs them."""

import os
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import ClassVar, Protocol, Self

from lesstests.privacy import private_file, write_private


@dataclass(frozen=True, slots=True, order=True)
class JavaTest:
    """One TestNG test method, named by its class and method."""

    class_name: str
    method: str

    @property
    def id(self) -> str:
        """The name TestNG takes on its command line, like `generations.single_agent.Pet.addPetWithValidData`."""
        return f"{self.class_name}.{self.method}"

    @classmethod
    def from_id(cls, test_id: str) -> Self:
        """Split a test id back into class and method.

        Returns:
            The test.
        """
        class_name, method = test_id.rsplit(".", 1)
        return cls(class_name, method)


class MaskedJava:
    """Java source with every literal and comment blanked out, at the same length, so offsets stay valid."""

    # Literals match before comments, so a "/*" inside a string can't open a comment.
    _LITERALS_AND_COMMENTS = re.compile(
        r'"""(?:\\[\s\S]|(?!""")[^\\])*"""|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|//[^\n]*|/\*[\s\S]*?\*/'
    )

    def __init__(self, text: str) -> None:
        """Mask the text once."""
        self.text = text
        self.masked = self._LITERALS_AND_COMMENTS.sub(self._blank, text)

    @staticmethod
    def _blank(match: re.Match[str]) -> str:
        """Keep the quotes of a literal and fill the rest with `x`, so a `(` or `,` inside it can't count.

        Returns:
            The blanked text, as long as the original.
        """
        text = match.group()
        if text.startswith(('"', "'")):
            quote = 3 if text.startswith('"""') else 1
            return text[:quote] + "x" * (len(text) - 2 * quote) + text[-quote:]
        return re.sub(r"[^\n]", " ", text)

    def closing(self, opening: int) -> int:
        """Find the bracket that closes the one at `opening`.

        Returns:
            The offset of the closing bracket.

        Raises:
            ValueError: If it never closes.
        """
        pairs = {"(": ")", "{": "}", "[": "]"}
        stack = []
        for offset in range(opening, len(self.masked)):
            char = self.masked[offset]
            if char in pairs:
                stack.append(pairs[char])
            elif char in pairs.values():
                if not stack or stack.pop() != char:
                    raise ValueError(f"Unbalanced {char!r} at {offset}")
                if not stack:
                    return offset
        raise ValueError(f"The bracket at {opening} never closes")

    def split_arguments(self, opening: int) -> list[tuple[int, int]]:
        """Split the arguments of the call whose `(` sits at `opening`.

        Returns:
            The start and end offset of every argument, with the spaces around it trimmed.
        """
        end = self.closing(opening)
        spans, start, depth = [], opening + 1, 0
        for offset in range(opening + 1, end):
            char = self.masked[offset]
            if char in "([{":
                depth += 1
            elif char in ")]}":
                depth -= 1
            elif char == "," and depth == 0:
                spans.append(self._trim(start, offset))
                start = offset + 1
        if self.masked[start:end].strip():
            spans.append(self._trim(start, end))
        return spans

    def _trim(self, start: int, end: int) -> tuple[int, int]:
        while start < end and self.masked[start].isspace():
            start += 1
        while end > start and self.masked[end - 1].isspace():
            end -= 1
        return start, end


class JavaSuite:
    """The TestNG tests in one package of a Maven project, such as `generations.single_agent`."""

    _PACKAGE = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)
    _TYPE = re.compile(r"\b(?:class|interface|enum|record)\s+([\w$]+)(?![\w$])[^;{}]*\{")
    _ARGS = r"\((?:[^()]|\([^()]*\))*\)"
    _TEST = rf"@(?:org\.testng\.annotations\.)?Test\b(?P<args>\s*{_ARGS})?\s*"
    _NEXT = rf"(?:@[\w.]+(?:\s*{_ARGS})?\s*)*"
    _ACCESS = r"public|protected|private"
    TEST_METHOD = re.compile(
        _TEST + _NEXT + rf"(?:(?:{_ACCESS}|static|final|synchronized|strictfp|default)\s+)*"
        r"(?:<[^;{}()]+>\s*)?void\s+(?P<name>[\w$]+)\s*\("
    )
    _CLASS_TEST = re.compile(_TEST + _NEXT + rf"(?:(?:{_ACCESS}|static|final|abstract|strictfp)\s+)*class\b")
    _DISABLED = re.compile(r"\benabled\s*=\s*(?:\(\s*)*false\b(?:\s*\))*\s*(?=,|$)")

    def __init__(self, project: Path, package: str) -> None:
        """Point at a package inside the project's `src/test/java`."""
        self.project = project
        self.package = package

    @property
    def folder(self) -> Path:
        """The source folder of the package."""
        return self.project / "src" / "test" / "java" / Path(*self.package.split("."))

    def tests(self) -> list[JavaTest]:
        """Find every enabled `@Test` method by reading the sources.

        Returns:
            The tests, sorted by class and method.

        Raises:
            FileNotFoundError: If the package folder does not exist.
        """
        if not self.folder.is_dir():
            raise FileNotFoundError(f"No test package at {self.folder}")
        return sorted(test for path in sorted(self.folder.rglob("*.java")) for test, _ in self._tests_in(path))

    def sources(self) -> dict[JavaTest, str]:
        """Read the text of every enabled `@Test` method, from its `@Test` to its closing brace.

        Returns:
            The method text per test.

        Raises:
            FileNotFoundError: If the package folder does not exist.
        """
        if not self.folder.is_dir():
            raise FileNotFoundError(f"No test package at {self.folder}")
        return {test: text for path in sorted(self.folder.rglob("*.java")) for test, text in self._tests_in(path)}

    def _tests_in(self, path: Path) -> list[tuple[JavaTest, str]]:
        java = MaskedJava(path.read_text(encoding="utf-8"))
        source = java.masked
        if self._CLASS_TEST.search(source):
            raise ValueError(
                f"{path} puts @Test on the class. Move @Test and its settings to each test method "
                "and leave helper methods unannotated"
            )
        package = self._PACKAGE.search(source)
        prefix = f"{package.group(1)}." if package else ""
        return [
            (JavaTest(prefix + owner, match.group("name")), java.text[match.start() : java.closing(body) + 1])
            for owner, match, body in self.methods(java)
        ]

    @classmethod
    def methods(cls, java: MaskedJava) -> Iterator[tuple[str, re.Match[str], int]]:
        """Find enabled TestNG methods in their declaring classes.

        Yields:
            The binary class name without the package, the declaration and the opening brace of the body.
        """
        declarations = iter(cls._TYPE.finditer(java.masked))
        upcoming = next(declarations, None)
        owners: list[tuple[str, int]] = []
        for match in cls.TEST_METHOD.finditer(java.masked):
            if cls._DISABLED.search(match.group("args") or ""):
                continue
            while upcoming is not None and upcoming.start() < match.start():
                while owners and owners[-1][1] < upcoming.start():
                    owners.pop()
                owners.append((upcoming.group(1), java.closing(upcoming.end() - 1)))
                upcoming = next(declarations, None)
            while owners and owners[-1][1] < match.start():
                owners.pop()
            if owners:
                # A parameter annotation can contain an array initializer before the real body.
                parameters_end = java.closing(match.end() - 1)
                yield "$".join(name for name, _ in owners), match, java.masked.index("{", parameters_end)


class SourceFix(Protocol):
    """A mechanical edit that lets a generated test file compile, the kind an IDE makes for you."""

    def fix(self, path: Path, source: str) -> str:
        """Edit one Java file.

        Returns:
            The new source, or the same one when nothing needed a change.
        """
        ...


@dataclass(frozen=True, slots=True)
class MissingImports:
    """Adds an import for each class a file names but never imports, like `java.util.Map`.

    Only for files that do not compile, since a wildcard import of another package can already cover the name.
    """

    classes: tuple[str, ...]

    _PACKAGE = re.compile(r"^\s*package\s+[\w.]+\s*;[^\n]*\n", re.MULTILINE)

    def fix(self, path: Path, source: str) -> str:
        """Put the missing imports right under the package line.

        Returns:
            The new source.
        """
        masked = MaskedJava(source).masked
        missing = [name for name in self.classes if self._missing(masked, name)]
        if not missing:
            return source
        package = self._PACKAGE.search(masked)
        at = package.end() if package else 0
        return source[:at] + "".join(f"import {name};\n" for name in missing) + source[at:]

    @staticmethod
    def _missing(masked: str, name: str) -> bool:
        package, simple = name.rsplit(".", 1)
        imported = rf"^\s*import\s+(?:[\w.]+\.{simple}|{re.escape(package)}\.\*)\s*;"
        return re.search(rf"\b{simple}\b", masked) is not None and not re.search(imported, masked, re.MULTILINE)


@dataclass(frozen=True, slots=True)
class ClassNameFromFile:
    """Names a file's public class after the file, as javac demands. `Auth.java` with `class AuthTest` becomes `Auth`.

    Every use of the old name in the code changes with it, so constructors keep working. Literals, annotations and
    qualified names like `org.testng.annotations.Test` stay as they are.
    """

    _CLASS = re.compile(r"\bpublic\s+(?:(?:final|abstract)\s+)*class\s+(\w+)")

    def fix(self, path: Path, source: str) -> str:
        """Rename the top level public class when its name and the file name differ.

        Returns:
            The new source.
        """
        masked = MaskedJava(source).masked
        found = next((match for match in self._CLASS.finditer(masked) if self._top_level(masked, match.start())), None)
        if found is None or found.group(1) == path.stem:
            return source
        spans = [match.span() for match in re.finditer(rf"(?<![.@])\b{found.group(1)}\b", masked)]
        for start, end in reversed(spans):
            source = source[:start] + path.stem + source[end:]
        return source

    @staticmethod
    def _top_level(masked: str, offset: int) -> bool:
        return masked.count("{", 0, offset) == masked.count("}", 0, offset)


@dataclass(frozen=True, slots=True)
class Overlay:
    """A file or folder put into the project copy before it compiles. A folder replaces the target folder.

    The `fixes` run on every Java file the overlay puts in.
    """

    source: Path
    target: str
    fixes: tuple[SourceFix, ...] = ()

    def apply(self, workdir: Path) -> None:
        """Copy the source into the project copy.

        Raises:
            FileNotFoundError: If the source does not exist.
        """
        target = workdir / self.target
        if self.source.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(self.source, target)
        elif self.source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.source, target)
        else:
            raise FileNotFoundError(f"Nothing to put into the project at {self.source}")
        if self.fixes:
            self._fix(target)

    def _fix(self, target: Path) -> None:
        for path in [target] if target.is_file() else sorted(target.rglob("*.java")):
            source = path.read_text(encoding="utf-8")
            fixed = source
            for fix in self.fixes:
                fixed = fix.fix(path, fixed)
            if fixed != source:
                path.write_text(fixed, encoding="utf-8")


class CompileError(RuntimeError):
    """Maven, Gradle or javac could not build the copy of a project."""


class BuiltProject(Protocol):
    """A compiled copy of a project that a test JVM runs from."""

    @property
    def workdir(self) -> Path:
        """The copy."""
        ...

    @property
    def run_folder(self) -> Path:
        """Where the test JVM starts, so relative paths in the tests resolve as they do in the build."""
        ...

    @property
    def classpath(self) -> str:
        """Everything the tests need, compiled tests first."""
        ...

    @property
    def test_roots(self) -> list[Path]:
        """The folders that hold the compiled tests."""
        ...

    @property
    def java(self) -> str:
        """The java binary that runs the tests."""
        ...

    @property
    def jvm_arguments(self) -> list[str]:
        """The flags the project's own build gives a test JVM, such as its heap size."""
        ...

    def prepare(self) -> None:
        """Copy the project, apply the overlays and compile it."""
        ...


@dataclass(frozen=True, slots=True)
class JavaHelpers:
    """Java files of lesstests compiled on their own against a project's test classpath.

    The project's own compile checks never see them.
    """

    sources: tuple[Path, ...]
    output: Path

    def compile(self, javac: str, classpath: str) -> None:
        """Compile the helpers into `output`. No helpers means no javac.

        Raises:
            CompileError: If javac fails.
        """
        if not self.sources:
            return
        command = [javac, "-d", str(self.output), "-cp", classpath, *map(str, self.sources)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, errors="replace")
        except FileNotFoundError as error:
            raise CompileError(f"No javac at {javac!r} to compile the lesstests helpers. Use a JDK") from error
        if result.returncode != 0:
            output = f"{result.stdout[-4000:]}{result.stderr[-4000:]}"
            raise CompileError(f"javac failed on the lesstests helpers:\n{output}")

    def first_on(self, classpath: str) -> str:
        """Put the compiled helpers in front of a classpath.

        Returns:
            The classpath.
        """
        return os.pathsep.join([str(self.output), classpath]) if self.sources else classpath


class ProjectCopy:
    """Copies a project folder without its build output and puts the overlays in, so the source never changes."""

    def __init__(self, source: Path, workdir: Path, overlays: tuple[Overlay, ...], ignored: tuple[str, ...]) -> None:
        """Set up the copy without making it yet. The overlays go in after the copy, in order."""
        self.source = source
        self.workdir = workdir
        self.overlays = overlays
        self._ignored = ignored

    def make(self) -> None:
        """Copy the project and apply the overlays, replacing an older copy.

        Raises:
            ValueError: If the copy would sit inside the project, or the project inside the copy.
        """
        source, workdir = self.source.resolve(), self.workdir.resolve()
        if workdir.is_relative_to(source) or source.is_relative_to(workdir):
            raise ValueError(f"The copy at {workdir} can't sit inside {source} or hold it. Pick another --out")
        if workdir.exists():
            shutil.rmtree(workdir)
        shutil.copytree(source, workdir, ignore=shutil.ignore_patterns(*self._ignored))
        for overlay in self.overlays:
            overlay.apply(self.workdir)


class MavenProject:
    """A private copy of a Maven project, compiled once, so the original folder never changes."""

    LISTENER = "lesstests.LesstestsProxyListener"

    def __init__(
        self, source: Path, workdir: Path, overlays: tuple[Overlay, ...] = (), helpers: tuple[Path, ...] = ()
    ) -> None:
        """Set up the copy without making it yet. The overlays go in after the copy, in order."""
        self.source = source
        self.workdir = workdir
        self.overlays = overlays
        self.helpers = helpers

    @property
    def run_folder(self) -> Path:
        """The copy itself, where Maven runs the tests."""
        return self.workdir

    @property
    def test_roots(self) -> list[Path]:
        """Maven's folder of compiled tests."""
        return [self.workdir / "target" / "test-classes"]

    @property
    def java(self) -> str:
        """The java on the PATH, since Maven projects of the study build with it."""
        return "java"

    @property
    def jvm_arguments(self) -> list[str]:
        """None, since Maven's Surefire settings play no part in how the tool runs the tests."""
        return []

    @classmethod
    def support_overlay(cls) -> Overlay:
        """Place the TestNG listener that sends RestAssured through the intercepting proxy.

        Returns:
            The overlay.
        """
        package, name = cls.LISTENER.rsplit(".", 1)
        source = Path(__file__).parents[1] / "support" / f"{name}.java"
        return Overlay(source, str(Path("src", "test", "java", *package.split("."), f"{name}.java")))

    @property
    def _java_helpers(self) -> JavaHelpers:
        return JavaHelpers(self.helpers, self.workdir / "lesstests-classes")

    def compile_listener(self, output: Path) -> Path:
        """Compile the proxy listener even for an older recorded project.

        Returns:
            The extra classpath directory for this run.
        """
        classes = output / "listener-classes"
        classes.mkdir(parents=True, exist_ok=True)
        source = self.support_overlay().source
        subprocess.run(["javac", "-cp", self.classpath, "-d", str(classes), str(source)], check=True)
        return classes.resolve()

    def prepare(self) -> None:
        """Copy the whole project without its build output, apply the overlays, compile and write the classpath.

        Raises:
            CompileError: If Maven fails or builds tests only in child modules.
        """
        ProjectCopy(self.source, self.workdir, self.overlays, ("target", ".git")).make()
        command = ["mvn", "-q", "-B", "test-compile", "dependency:build-classpath", "-Dmdep.outputFile=classpath.txt"]
        result = subprocess.run(command, cwd=self.workdir, capture_output=True, text=True, errors="replace")
        if result.returncode != 0:
            raise CompileError(f"Maven failed in {self.workdir}:\n{result.stdout[-4000:]}{result.stderr[-4000:]}")
        if not any(self.test_roots[0].rglob("*.class")):
            # The copy had no target folders before Maven ran, so these tests belong to modules it just built.
            modules = sorted(
                str(root.parent.parent.relative_to(self.workdir))
                for root in self.workdir.glob("*/**/target/test-classes")
                if any(root.rglob("*.class"))
            )
            if modules:
                raise CompileError(
                    "Maven compiled tests in child modules only. Give --project a module that builds on its own. "
                    f"Modules with tests: {', '.join(modules)}"
                )
        if self.helpers:
            self._java_helpers.compile("javac", self._project_classpath)

    @property
    def _project_classpath(self) -> str:
        dependencies = (self.workdir / "classpath.txt").read_text(encoding="utf-8").strip()
        target = self.workdir / "target"
        return ":".join([str(target / "test-classes"), str(target / "classes"), dependencies])

    @property
    def classpath(self) -> str:
        """The helpers, compiled tests, compiled main code and every dependency, in that order."""
        return self._java_helpers.first_on(self._project_classpath)


class GradleProject:
    """A private copy of one module of a Gradle project, compiled once by the project's own wrapper.

    An init script from `support/` asks Gradle for the test classpath, the compiled test folders, the java binary
    of the module's toolchain and the flags of its test task. Gradle runs on the `JAVA_HOME` of this process, which
    has to be new enough for the project's build plugins. The helpers are Java files of lesstests. They get compiled
    on their own against the test runtime classpath, so the project's compile checks never see them.
    """

    INIT_SCRIPT = Path(__file__).parents[1] / "support" / "lesstests-classpath.gradle"

    def __init__(
        self,
        source: Path,
        workdir: Path,
        module: str,
        overlays: tuple[Overlay, ...] = (),
        env: dict[str, str] | None = None,
        helpers: tuple[Path, ...] = (),
    ) -> None:
        """Set up the copy without making it yet. `module` is a Gradle path like `:integration-tests`."""
        self.source = source
        self.workdir = workdir
        self.module = module
        self.overlays = overlays
        self._env = env or {}
        self.helpers = helpers

    @property
    def _java_helpers(self) -> JavaHelpers:
        return JavaHelpers(self.helpers, self.workdir / "lesstests-classes")

    @staticmethod
    def folder_of(module: str) -> str:
        """Turn a Gradle path into the module's folder, like `:integration-tests` into `integration-tests`.

        Returns:
            The folder, relative to the project.
        """
        return str(Path(*module.strip(":").split(":")))

    @property
    def run_folder(self) -> Path:
        """The working directory Gradle gives its test JVM, or the default for older copies."""
        if (self.workdir / "lesstests-run-folder.txt").is_file():
            return Path(self._written("lesstests-run-folder.txt"))
        return self.workdir / self.folder_of(self.module)

    def prepare(self) -> None:
        """Copy the project without its build output, apply the overlays and compile the module's tests.

        Raises:
            CompileError: If Gradle fails.
        """
        ProjectCopy(self.source, self.workdir, self.overlays, ("build", ".gradle", ".git")).make()
        command = [
            "./gradlew",
            "--no-daemon",
            "--console=plain",
            "-q",
            "--init-script",
            str(self.INIT_SCRIPT),
            f"-Plesstests.module={self.module}",
            f"{self.module.rstrip(':')}:lesstestsClasspath",
        ]
        result = subprocess.run(
            command,
            cwd=self.workdir,
            capture_output=True,
            text=True,
            errors="replace",
            env={**os.environ, **self._env},
        )
        if result.returncode != 0:
            raise CompileError(f"Gradle failed in {self.workdir}:\n{result.stdout[-4000:]}{result.stderr[-4000:]}")
        if self.helpers:
            javac = str(Path(self.java).with_name("javac"))
            self._java_helpers.compile(javac, self._written("lesstests-classpath.txt"))

    @property
    def classpath(self) -> str:
        """The helpers first, then the module's test runtime classpath as Gradle gave it."""
        return self._java_helpers.first_on(self._written("lesstests-classpath.txt"))

    @property
    def test_roots(self) -> list[Path]:
        """The module's compiled test folders."""
        return [Path(root) for root in self._written("lesstests-test-roots.txt").split(os.pathsep) if root]

    @property
    def java(self) -> str:
        """The java binary of the module's toolchain."""
        return self._written("lesstests-java.txt")

    @property
    def jvm_arguments(self) -> list[str]:
        """The flags of the module's test task, one per line of the file."""
        return [line for line in self._written("lesstests-jvm-args.txt").splitlines() if line]

    def _written(self, name: str) -> str:
        """Read a file the init script wrote, with its paths moved to where the copy sits now.

        Returns:
            The text.
        """
        text = (self.workdir / name).read_text(encoding="utf-8").strip()
        root = self.workdir / "lesstests-root.txt"
        if root.exists():
            text = text.replace(root.read_text(encoding="utf-8").strip(), str(self.workdir.resolve()))
        return text


@dataclass(frozen=True, slots=True)
class JvmSettings:
    """Extra system properties, environment variables and TestNG listeners for a test JVM.

    `env` may hold credentials, so the console logs hide its values. `public_env` holds plain settings, like the
    address Fineract's tests read, which stay readable in the logs.
    """

    SHORTEST_HIDDEN_VALUE: ClassVar[int] = 8
    _BEARER_TOKEN: ClassVar[re.Pattern[str]] = re.compile(r"(?i)(\bbearer\s+)[\w.~+/=-]{8,}")

    properties: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    listeners: tuple[str, ...] = ()
    public_env: dict[str, str] = field(default_factory=dict)
    classpath: tuple[Path, ...] = ()
    heap_mib: int | None = None

    def merged(self, other: "JvmSettings") -> "JvmSettings":
        """Join two settings. The other one wins where both set the same name.

        Returns:
            The joined settings.
        """
        listeners = self.listeners + tuple(name for name in other.listeners if name not in self.listeners)
        return JvmSettings(
            {**self.properties, **other.properties},
            {**self.env, **other.env},
            listeners,
            {**self.public_env, **other.public_env},
            self.classpath + other.classpath,
            other.heap_mib if other.heap_mib is not None else self.heap_mib,
        )

    def heap_arguments(self, project_flags: list[str]) -> list[str]:
        """Cap the heap without silently overriding the build or the environment.

        Returns:
            Flags for the test JVM, empty when Record sets no limit.

        Raises:
            ValueError: If the limit is invalid or another option could override it.
        """
        if self.heap_mib is None:
            return []
        if self.heap_mib <= 0:
            raise ValueError("--test-heap-mib needs a positive number of MiB")
        env = self.environment() or os.environ
        flags = list(project_flags)
        for key in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS"):
            flags.extend(shlex.split(env.get(key, "")))
        if any(flag.startswith(("-Xmx", "-XX:MaxHeapSize=", "-XX:-ExitOnOutOfMemoryError", "@")) for flag in flags):
            raise ValueError("--test-heap-mib conflicts with existing JVM options")
        return [f"-Xmx{self.heap_mib}m", "-XX:+ExitOnOutOfMemoryError"]

    def java_arguments(self) -> list[str]:
        """Turn the properties into `-D` flags, which go before the main class.

        Returns:
            The flags.
        """
        return [f"-D{key}={value}" for key, value in self.properties.items()]

    def testng_arguments(self) -> list[str]:
        """Name the listeners for TestNG, which go after the main class.

        Returns:
            The arguments, empty when there is no listener.
        """
        return ["-listener", ",".join(self.listeners)] if self.listeners else []

    def environment(self) -> dict[str, str] | None:
        """Build the child environment.

        Returns:
            This process's environment plus the extra variables, or None to inherit it unchanged.
        """
        extra = {**self.public_env, **self.env}
        return {**os.environ, **extra} if extra else None

    def hide_secrets(self, text: str) -> str:
        """Replace every bearer token and every env value of `SHORTEST_HIDDEN_VALUE` characters or more.

        The env holds credentials. A client that logs its requests prints them, and also the access token it got
        for them, which the env never held. A shorter env value would also wipe out ordinary words and numbers.

        Returns:
            The text with `<redacted>` in their place.
        """
        for value in sorted(self.env.values(), key=len, reverse=True):
            if len(value) >= self.SHORTEST_HIDDEN_VALUE:
                text = text.replace(value, "<redacted>")
        return self._BEARER_TOKEN.sub(r"\1<redacted>", text)


class Outcome(StrEnum):
    """How one test ended."""

    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class RunResult:
    """The outcome of running one test alone, with the time the JVM took."""

    outcome: Outcome
    seconds: float
    exit_code: int | None = None


@dataclass(frozen=True, slots=True)
class SuiteRun:
    """The outcome of every test of one whole run in a single JVM, with the wall clock of that JVM.

    `finished` is False when the JVM hit the suite timeout and got stopped.
    """

    outcomes: dict[JavaTest, Outcome]
    seconds: float
    finished: bool = True


class Launcher(Protocol):
    """A test framework's side of a test JVM: its main class, its arguments and its report."""

    def one(self, test: JavaTest, reports: Path, settings: JvmSettings) -> list[str]:
        """Build the main class and the arguments that run one test.

        Returns:
            The arguments after the classpath.
        """
        ...

    def many(self, tests: list[JavaTest], name: str, reports: Path, settings: JvmSettings) -> list[str]:
        """Build the main class and the arguments that run these tests together.

        Returns:
            The arguments after the classpath.
        """
        ...

    def outcomes(self, reports: Path, tests: list[JavaTest]) -> dict[JavaTest, Outcome]:
        """Read the outcome of every test from the report.

        Returns:
            The outcomes. A test missing from the report counts as an error.
        """
        ...


class TestNgLauncher:
    """Runs TestNG with `-methods` for one test and with a suite file for many."""

    __test__ = False
    MAIN = "org.testng.TestNG"
    SITE = (
        "index.html",
        "testng-reports.css",
        "testng-reports1.css",
        "testng-reports.js",
        "testng-reports2.js",
        "jquery-3.6.0.min.js",
        "collapseall.gif",
        "bullet_point.png",
        "navigator-bullet.png",
        "failed.png",
        "passed.png",
        "skipped.png",
    )
    _STATUS = {"PASS": Outcome.PASSED, "FAIL": Outcome.FAILED, "SKIP": Outcome.SKIPPED}
    _WORST_FIRST = (Outcome.FAILED, Outcome.ERROR, Outcome.SKIPPED, Outcome.PASSED)

    def one(self, test: JavaTest, reports: Path, settings: JvmSettings) -> list[str]:
        """Name the test with `-methods`.

        Returns:
            The arguments after the classpath.
        """
        return [self.MAIN, "-d", str(reports), *settings.testng_arguments(), "-methods", test.id]

    def many(self, tests: list[JavaTest], name: str, reports: Path, settings: JvmSettings) -> list[str]:
        """Write a suite file that lists every method, since a suite can list hundreds of them.

        Returns:
            The arguments after the classpath.
        """
        suite_file = reports / "suite.xml"
        write_private(suite_file, self.suite_xml(tests, name))
        return [self.MAIN, "-d", str(reports), *settings.testng_arguments(), str(suite_file)]

    def outcomes(self, reports: Path, tests: list[JavaTest]) -> dict[JavaTest, Outcome]:
        """Read `testng-results.xml`.

        Returns:
            The outcome of every test.

        Raises:
            ValueError: If TestNG also ran an unrequested nested test.
        """
        if not tests:
            return {}
        found = self._index(reports / "testng-results.xml")
        # TestNG can automatically run public nested classes even with an explicit method list.
        for extra in sorted(found.keys() - set(tests)):
            if "$" in extra.class_name and any(extra.class_name.startswith(t.class_name + "$") for t in tests):
                raise ValueError(
                    f"TestNG also ran {extra.id}. Its traffic cannot be separated from the requested tests"
                )
        return {test: found.get(test, Outcome.ERROR) for test in tests}

    @staticmethod
    def suite_xml(tests: Iterable[JavaTest], name: str) -> str:
        """Write a TestNG suite that runs exactly these methods, grouped by class in a stable order.

        Returns:
            The suite as XML text.
        """
        suite = ET.Element("suite", name=name)
        block = ET.SubElement(suite, "test", {"name": name, "preserve-order": "true"})
        classes = ET.SubElement(block, "classes")
        by_class: dict[str, list[str]] = {}
        for test in sorted(tests):
            by_class.setdefault(test.class_name, []).append(test.method)
        for class_name, methods in by_class.items():
            methods_node = ET.SubElement(ET.SubElement(classes, "class", name=class_name), "methods")
            for method in methods:
                ET.SubElement(methods_node, "include", name=method)
        doctype = '<!DOCTYPE suite SYSTEM "https://testng.org/testng-1.0.dtd">'
        return f'<?xml version="1.0" encoding="UTF-8"?>\n{doctype}\n{ET.tostring(suite, encoding="unicode")}\n'

    @classmethod
    def _index(cls, report: Path) -> dict[JavaTest, Outcome]:
        """Keep the worst result of each method across retries and repeated classes.

        Returns:
            The outcomes by test, or an empty mapping for a missing report.
        """
        found: dict[JavaTest, Outcome] = {}
        if report.exists():
            for node in ET.parse(report).iter("class"):
                name = node.get("name")
                if name is None:
                    continue
                for method in node.iter("test-method"):
                    method_name = method.get("name")
                    if method_name is None or method.get("is-config") == "true":
                        continue
                    test = JavaTest(name, method_name)
                    status = cls._STATUS.get(method.get("status", ""), Outcome.ERROR)
                    if test not in found or cls._WORST_FIRST.index(status) < cls._WORST_FIRST.index(found[test]):
                        found[test] = status
        return found

    @classmethod
    def _read_outcome(cls, report: Path, test: JavaTest) -> Outcome:
        """Read one test from a standalone report.

        Returns:
            The worst outcome, or an error when the report or the test is missing.
        """
        return cls._index(report).get(test, Outcome.ERROR)

    @staticmethod
    def archive_site(reports: Path) -> None:
        """Pack the TestNG index and its static files together. Leave other reports and listener files in place."""
        files = [reports / name for name in TestNgLauncher.SITE]
        if any(path.is_symlink() or not path.is_file() for path in files):
            return
        site = reports / "testng-site.zip"
        try:
            private_file(site, exclusive=True).close()
            with zipfile.ZipFile(site, "w", zipfile.ZIP_DEFLATED) as archive:
                for path in files:
                    archive.write(path, path.name)
        except FileExistsError:
            return
        for path in files:
            path.unlink()


class JUnitLauncher:
    """Runs JUnit 5 tests through `LesstestsJUnit`, which the toolchain compiles next to the copy of the project."""

    MAIN = "lesstests.LesstestsJUnit"
    SOURCE = Path(__file__).parents[1] / "support" / "LesstestsJUnit.java"
    HELPERS = (SOURCE, SOURCE.with_name("FaultEvidence.java"))

    # `LesstestsJUnit` writes TestNG's status words on purpose.
    _STATUS = TestNgLauncher._STATUS

    def one(self, test: JavaTest, reports: Path, settings: JvmSettings) -> list[str]:
        """Run one test the same way as many.

        Returns:
            The arguments after the classpath.
        """
        return self.many([test], test.id, reports, settings)

    def many(self, tests: list[JavaTest], name: str, reports: Path, settings: JvmSettings) -> list[str]:
        """List the tests in a file, one class and method per line.

        Returns:
            The arguments after the classpath.
        """
        selection = reports / "selection.tsv"
        write_private(selection, "".join(f"{test.class_name}\t{test.method}\n" for test in tests))
        return [self.MAIN, "run", str(reports), str(selection)]

    def outcomes(self, reports: Path, tests: list[JavaTest]) -> dict[JavaTest, Outcome]:
        """Read `results.tsv`. `LesstestsJUnit` writes `MISSING` for a method it never saw finish.

        Returns:
            The outcome of every test.
        """
        path = reports / "results.tsv"
        found: dict[JavaTest, Outcome] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                class_name, method, status = line.split("\t")
                found[JavaTest(class_name, method)] = self._STATUS.get(status, Outcome.ERROR)
        return {test: found.get(test, Outcome.ERROR) for test in tests}


class SuiteFinder(Protocol):
    """Finds the tests of a suite."""

    def tests(self) -> list[JavaTest]:
        """Find the tests.

        Returns:
            The tests, sorted by class and method.
        """
        ...


class JUnitSuite:
    """The JUnit 5 tests of a compiled project, as the project's own JUnit Platform finds them.

    This catches package private methods, inherited tests, nested classes and parameterized tests. `@Disabled`
    ones stay out. An empty package means every test.
    """

    def __init__(self, project: BuiltProject, package: str, settings: JvmSettings | None = None) -> None:
        """Point at a compiled project and the package whose tests make up the suite."""
        self.project = project
        self.package = package
        self._settings = settings or JvmSettings()

    def tests(self) -> list[JavaTest]:
        """Ask `LesstestsJUnit discover` for every test method.

        Returns:
            The tests in the order JUnit runs them, which keeps the tests of a class together.

        Raises:
            RuntimeError: If the discovery JVM fails.
        """
        out = self.project.workdir / "lesstests-tests.tsv"
        roots = [str(root) for root in self.project.test_roots]
        command = JvmRunner.java_command(
            self.project, self._settings, [JUnitLauncher.MAIN, "discover", str(out), *roots]
        )
        result = subprocess.run(
            command,
            cwd=self.project.run_folder,
            capture_output=True,
            text=True,
            errors="replace",
            env=self._settings.environment(),
        )
        if result.returncode != 0:
            output = self._settings.hide_secrets(f"{result.stdout[-4000:]}{result.stderr[-4000:]}")
            raise RuntimeError(f"JUnit could not list the tests:\n{output}")
        found = [JavaTest(*line.split("\t")) for line in out.read_text(encoding="utf-8").splitlines() if line]
        prefix = f"{self.package}." if self.package else ""
        return [test for test in found if test.class_name.startswith(prefix)]


class JvmRunner:
    """Runs tests in a fresh JVM, from the project's run folder so relative paths in tests resolve."""

    def __init__(
        self,
        project: BuiltProject,
        output: Path,
        timeout: float = 300.0,
        settings: JvmSettings | None = None,
        launcher: Launcher | None = None,
        suite_timeout: float = 1800.0,
    ) -> None:
        """Keep the project, the folder for reports and console logs, the JVM settings and the test framework."""
        self._project = project
        self._output = output
        self._timeout = timeout
        self._settings = settings or JvmSettings()
        self._launcher = launcher or TestNgLauncher()
        self._suite_timeout = suite_timeout
        self.compact_testng = False

    def run(self, test: JavaTest) -> RunResult:
        """Run one test alone.

        Returns:
            Its outcome. A test missing from the report, or a JVM that hangs, counts as an error.
        """
        reports = self._fresh(self._output / test.id)
        started = time.monotonic()
        code = self._java(self._launcher.one(test, reports, self._settings), reports, self._timeout)
        if code is None:
            return RunResult(Outcome.ERROR, time.monotonic() - started)
        result = RunResult(self._launcher.outcomes(reports, [test])[test], time.monotonic() - started, code)
        if (
            self.compact_testng
            and code == 0
            and result.outcome is Outcome.PASSED
            and isinstance(self._launcher, TestNgLauncher)
        ):
            self._launcher.archive_site(reports)
        return result

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        """Run all these tests together in one JVM.

        Returns:
            The outcome of every test and the times. Every test counts as an error when the JVM hangs.
        """
        reports = self._fresh(self._output / name)
        arguments = self._launcher.many(tests, name, reports, self._settings)
        started = time.monotonic()
        finished = self._java(arguments, reports, self._suite_timeout)
        seconds = time.monotonic() - started
        if finished is None:
            return SuiteRun(dict.fromkeys(tests, Outcome.ERROR), seconds, finished=False)
        return SuiteRun(self._launcher.outcomes(reports, tests), seconds)

    def command(self, arguments: list[str]) -> list[str]:
        """Put the JVM flags and the classpath in front of the launcher's arguments.

        Returns:
            The command.
        """
        return self.java_command(self._project, self._settings, arguments)

    @staticmethod
    def java_command(project: BuiltProject, settings: JvmSettings, arguments: list[str]) -> list[str]:
        """Build a java command: the project's flags, then the extra properties, then the classpath.

        Returns:
            The command.
        """
        flags = [*project.jvm_arguments, *settings.java_arguments()]
        flags.extend(settings.heap_arguments(flags))
        classpath = os.pathsep.join([*map(str, settings.classpath), project.classpath])
        return [project.java, *flags, "-cp", classpath, *arguments]

    def _java(self, arguments: list[str], reports: Path, timeout: float) -> int | None:
        """Run the JVM and keep its console output next to its reports.

        Returns:
            The exit status or None after a timeout.

        Raises:
            RuntimeError: If a limited JVM dies or reports that it ran out of memory.
        """
        try:
            result = subprocess.run(
                self.command(arguments),
                cwd=self._project.run_folder,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                env=self._settings.environment(),
            )
        except subprocess.TimeoutExpired:
            return None
        console = self._settings.hide_secrets(result.stdout + result.stderr)
        write_private(reports / "console.log", console)
        if self._settings.heap_mib is not None and result.returncode:
            # A normal TestNG failure can have the same exit status as a JVM out of memory.
            reported = (reports / "testng-results.xml").is_file() or (reports / "results.tsv").is_file()
            if (
                not reported
                or result.returncode in {-9, 137}
                or "Terminating due to java.lang.OutOfMemoryError" in console
            ):
                raise RuntimeError(f"Test JVM failed with a heap limit of {self._settings.heap_mib} MiB. See {reports}")
        return result.returncode

    @staticmethod
    def _fresh(folder: Path) -> Path:
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        return folder
