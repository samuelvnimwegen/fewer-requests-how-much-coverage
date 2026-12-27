"""Recognise a suite command and prepare its recording and repair runs."""

import os
import re
import shlex
import sys
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from lesstests.privacy import message
from lesstests.repair.runner import PYTEST_CODES, CommandRunner, IdStyle, JUnitIds, PytestIds
from lesstests.suite.jvm import SERIAL, Listener
from lesstests.suite.watch import LAYOUT, MARKS, SuiteJoin, Watch

NODE = ("jest", "vitest", "mocha", "playwright")
BUILDS = {"mvn": "maven", "mvnw": "maven", "gradle": "gradle", "gradlew": "gradle"}


def _literal(arguments: list[str]) -> str:
    """Quote literal arguments for a repair template.

    Returns:
        The arguments as shell words.

    Raises:
        ValueError: If a literal would turn into a repair placeholder.
    """
    command = shlex.join(arguments)
    if re.search(r"\{(tests|file|reports?)\}", command):
        raise ValueError("A runner argument contains a repair placeholder. Give an explicit --repair command.")
    return command


@dataclass(frozen=True)
class Suite(ABC):
    """The runner specific parts of an automatic reduction."""

    command: list[str]
    ids: ClassVar[IdStyle] = JUnitIds()
    hint = "Check that the runner uses the marks helper and runs the tests."

    @abstractmethod
    def recording(self, folder: Path, environment: dict[str, str], *, in_process: bool = False) -> list[str]:
        """Prepare the command and its private environment for recording.

        Returns:
            The arguments for the full suite.
        """

    @abstractmethod
    def default_repair(self, out: Path) -> str:
        """Build the command template for one selected list.

        Returns:
            The default repair command.
        """

    def runner(self, template: str, out: Path, environment: dict[str, str], before: str | None) -> CommandRunner:
        """Choose the default repair or use a custom JUnit XML command.

        Returns:
            A runner that sends requests directly to the API.

        Raises:
            ValueError: If the command lacks a list or report placeholder.
        """
        if not template:
            template = self.default_repair(out.resolve())
        if not ("{report}" in template or "{reports}" in template) or not (
            "{tests}" in template or "{file}" in template
        ):
            raise ValueError("The --repair command needs {report} or {reports} and either {tests} or {file}.")
        return CommandRunner(template, out / "checked/runs", self.ids, before, environment=environment)

    def test_failure(self, code: int) -> bool:
        """Check whether the runner can return this code for failed tests.

        Returns:
            True for exit code one.
        """
        return code == 1


@dataclass(frozen=True)
class Wrapper:
    """The recording switch, replay policy and output of a standalone helper."""

    module: str
    record: str
    replay: str
    join: bool
    hint: str
    options: tuple[str, ...] | None = None
    fresh: bool = False

    @property
    def control(self) -> bool:
        """Whether the helper sends marks to a local control port."""
        return self.record == "--control"


WRAPPERS = {
    "php": Wrapper(
        "php",
        "--out",
        "keep",
        False,
        "Check the LessTests Recorder listener on the Laravel or Symfony kernel.",
        fresh=True,
    ),
    "rails": Wrapper(
        "ruby",
        "--out",
        "keep",
        False,
        "Use ActionDispatch integration requests or RSpec request specs. Add --rack for Rack::Test.",
        ("--rspec", "--rack"),
        fresh=True,
    ),
    "go": Wrapper(
        "go",
        "--record",
        "--run",
        False,
        "Check defer lessTests(t)() and lessTestsServeHTTP in the Go tests.",
        ("--serial", "--run"),
    ),
    "dotnet": Wrapper(
        "dotnet",
        "--record",
        "--filter",
        True,
        "Check LessTests.cs and LessTests.MarkAttribute.Client.",
        ("--runner", "--filter"),
        fresh=True,
    ),
    "phoenix": Wrapper("elixir", "--out", "drop", False, "Check LessTests.install in the shared Phoenix ConnCase.", ()),
    "rust": Wrapper(
        "rust", "--control", "keep", True, "Point the Cargo test target at the API address from auto.", ("--test",)
    ),
    "robot": Wrapper("robot", "--control", "keep", True, "Check the Robot listener and the API variable in the suite."),
    "behave": Wrapper("behave", "--control", "keep", True, "Check the Behave scenario hooks and the API address."),
}


@dataclass(frozen=True)
class WrapperSuite(Suite):
    """Call the installed helper for recording and for each exact replay."""

    spec: Wrapper
    variable: str = ""
    direct: str = ""

    def _launcher(self) -> list[str]:
        return [sys.executable, "-m", "lesstests.suite." + self.spec.module]

    def _args(self, address: str, *, replay: bool = False) -> list[str]:
        args = self.command.copy()
        if self.spec.module == "php":
            options = [args.pop(0)] if args[:1] == ["--pest"] else []
            return [*options, "--", *(args[1:] if args[:1] == ["--"] else args)]
        if self.spec.module in ("robot", "behave"):
            variable = ["--variable", f"{self.variable}:{address}"] if self.spec.module == "robot" else []
            return ["--", *variable, *args]
        if replay and self.spec.replay == "drop":
            return []
        if replay and self.spec.replay.startswith("--"):
            for i, arg in enumerate(args):
                if arg.partition("=")[0] == self.spec.replay:
                    del args[i : i + (1 if "=" in arg else 2)]
                    break
        return args

    def recording(self, folder: Path, environment: dict[str, str], *, in_process: bool = False) -> list[str]:
        """Pass the fresh recording path or control port to the installed wrapper.

        Returns:
            The full wrapper command.
        """
        target = str(folder / LAYOUT if self.spec.module == "go" else folder)
        if self.spec.control:
            target = environment["LESSTESTS_CONTROL_PORT"]
        return [*self._launcher(), self.spec.record, target, *self._args(environment.get(self.variable, ""))]

    def default_repair(self, out: Path) -> str:
        """Ask the wrapper to verify the selected ids.

        Returns:
            The quoted command with only the two repair placeholders.
        """
        return (
            _literal(self._launcher())
            + " --file {file} --report {report} "
            + _literal(self._args(self.direct, replay=True))
        )


RUNNERS = ("pytest", "node", *NODE, *Listener.SERVICES, "maven", "gradle", *WRAPPERS)


class PytestSuite(Suite):
    """The pytest command and its standalone marks plugin."""

    ROOT = "pytest.root"
    ids = PytestIds()
    hint = "Check that the command runs pytest and inherits PYTHONPATH and PYTEST_ADDOPTS."

    def recording(self, folder: Path, environment: dict[str, str], *, in_process: bool = False) -> list[str]:
        """Load the plugin through pytest options.

        Returns:
            The original command.
        """
        path = environment.get("PYTHONPATH")
        plugin = str(Watch.plugin_folder().resolve())
        environment["PYTHONPATH"] = plugin + os.pathsep + path if path else plugin
        options = (
            shlex.join(["-p", "lesstests_marks", f"--lesstests-in-process={folder / LAYOUT}"])
            if in_process
            else Watch.plugin_arguments(folder)
        )
        environment["PYTEST_ADDOPTS"] = f"{options} {environment.get('PYTEST_ADDOPTS', '')}"
        environment["LESSTESTS_PYTEST_ROOT"] = str(folder / self.ROOT)
        return self.command

    @classmethod
    def take_root(cls, folder: Path) -> Path | None:
        """Read the folder the ids start from, as pytest told the marks plugin, and remove the note.

        Returns:
            The root, or None if the plugin could not write here, as in a container.
        """
        note = folder / cls.ROOT
        if not note.is_file():
            return None
        root = Path(note.read_text(encoding="utf-8"))
        note.unlink()
        return root

    def default_repair(self, out: Path) -> str:
        """Reuse the pytest launcher without the original test paths.

        Returns:
            The command for the selected node ids.
        """
        # Without the plugin its own options are unknown and stop pytest, so a project that sets one keeps it.
        names = ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
        files = [path for place in dict.fromkeys(self._places()) for name in names if (path := place / name).is_file()]
        settings = [os.environ.get("PYTEST_ADDOPTS", ""), *(path.read_text("utf-8", "replace") for path in files)]
        used = any("--randomly" in text for text in settings)
        order = "--randomly-dont-reorganize" if used else "-p no:randomly"
        return f"{_literal(self._launcher())} {order} {{tests}} --junitxml={{report}}"

    def _places(self) -> list[Path]:
        """List the folders that can hold the root of this suite.

        Returns:
            The working folder, the test paths of the command and the parents of both.
        """
        here = Path.cwd()
        places = [here, *here.parents]
        for word in self.command[len(self._launcher()) :]:
            target = here / word.partition("::")[0]
            if os.path.exists(target):  # noqa: PTH110
                places.extend([target, *target.parents])
        return places

    def _launcher(self) -> list[str]:
        """Find the start of the pytest options.

        Returns:
            The arguments up to and including pytest.

        Raises:
            ValueError: If a custom launcher needs an explicit repair command.
        """
        start = 2 if Path(self.command[0]).name == "uv" and self.command[1:2] == ["run"] else 0
        if len(self.command) > start and Path(self.command[start]).name in {"pytest", "py.test"}:
            return self.command[: start + 1]
        if self.command[start + 1 : start + 3] == ["-m", "pytest"]:
            return self.command[: start + 3]
        raise ValueError("Give --repair 'python -m pytest {tests} --junitxml={report}' for a custom launcher.")

    def prefix(self, tests: list[str], root: Path | None = None) -> str:
        """Find the way to the test files. Pytest writes ids from its root but reads them from the working folder.

        Without the root of the recording, or with one from another machine, the first folder with all files counts.

        Returns:
            The relative path to the root, or an empty text when it is the working folder or unknown.
        """
        here = Path.cwd()
        places = [*([root] if root else []), *self._places()]
        files = {test.partition("::")[0] for test in tests}
        found = next((place for place in places if all((place / file).is_file() for file in files)), here)
        return "" if found.resolve() == here.resolve() else os.path.relpath(found) + os.sep

    def explain_missing(self, code: int) -> None:
        """Explain the first unusable pytest check without replaying recording plugins."""
        if code in PYTEST_CODES:
            print(f"The first repair run exited with pytest code {code} ({PYTEST_CODES[code]}).", file=sys.stderr)
        options: list[str] = []
        valued = {"-m", "-c", "-p", "-o", "--ds", "--rootdir", "--confcutdir", "--import-mode", "--override-ini"}
        args = iter(self.command[len(self._launcher()) :])
        for arg in args:
            if arg == "--":
                break
            if arg == "-k":
                next(args, None)
            elif arg in valued:
                options.extend([arg, next(args, "")])
            elif (
                arg.partition("=")[0] in valued
                or arg[:2] in valued
                or arg in {"--reuse-db", "--nomigrations", "--no-migrations"}
            ):
                options.append(arg)
        if options:
            previous = '"$PYTEST_ADDOPTS "' if os.environ.get("PYTEST_ADDOPTS") else ""
            assignment = "PYTEST_ADDOPTS=" + previous + shlex.quote(shlex.join(options))
            print("Default repair drops pytest options. Move the ones you need before lesstests auto.", file=sys.stderr)
            if message(assignment) == assignment and assignment.isprintable():
                print(assignment, file=sys.stderr)
            else:
                print("Check your pytest setup options for private values before reusing them.", file=sys.stderr)


@dataclass(frozen=True)
class NodeSuite(Suite):
    """The Node helper uses the project's local runner and its original filters."""

    name: str
    options: tuple[str, ...] = ()

    def _launcher(self) -> list[str]:
        return ["node", *self.options, str(Watch.plugin_folder().resolve() / "run.cjs"), self.name]

    def recording(self, folder: Path, environment: dict[str, str], *, in_process: bool = False) -> list[str]:
        """Enable the reporter.

        Returns:
            The helper command with the original runner arguments.
        """
        mode = ["--in-process", str(folder)] if in_process else ["--marks", str(folder / MARKS)]
        return [*self._launcher(), *mode, "--", *self.command]

    def default_repair(self, out: Path) -> str:
        """Keep the original files and options for collection.

        Returns:
            The helper command with a list and a report.
        """
        return _literal(self._launcher()) + " --file {file} --report {report} -- " + _literal(self.command)

    def test_failure(self, code: int) -> bool:
        """Allow Mocha to return the number of failures.

        Returns:
            Whether the code could be a test failure.
        """
        return code == 1 or (self.name == "mocha" and 1 < code <= 255)


class MarkedRunner(CommandRunner):
    """Read fresh JVM method outcomes across modules, without scanning old XML reports."""

    def result(self, report: Path, tests: list[str], code: int) -> set[str] | None:
        """Require exactly the selected methods and a usable build result.

        Returns:
            The red methods or None if the build failed outside the tests or the list was incomplete.
        """
        if code not in (0, 1):
            return None
        if not (report / MARKS).exists():
            self.refused = "The build ended before any test ran"
            return None
        try:
            join = SuiteJoin.read(report / MARKS)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        outcomes = {mark.test: mark.outcome for mark in join.marks}
        if outcomes.keys() != set(tests) or (code and "failed" not in outcomes.values()):
            # Without the result of a listed test, that test may have ended the JVM.
            if outcomes.keys() >= set(tests):
                self.refused = "The build failed outside the tests or ran tests that are not in the list"
                self._usable = False
            return None
        red = {test for test, outcome in outcomes.items() if outcome != "passed"}
        return self.after_retries(red, [test for test in join.again if test not in red], code)


@dataclass(frozen=True)
class JvmSuite(Suite):
    """The same method listener for the original suite and each selected list."""

    framework: str
    classpath: str | None
    hint = "Check --runner junit or --runner testng and that the build loads the listener."

    @abstractmethod
    def launch(self, out: Path) -> list[str]:
        """Add the listener and serial execution options.

        Returns:
            The build command with the listener enabled.
        """

    @staticmethod
    def client() -> str:
        """Look for Ktor's test host in the build files here and one folder down. Spring wins when a build names both.

        Returns:
            The client to record in process.
        """
        names = ("pom.xml", "build.gradle", "build.gradle.kts", "gradle/libs.versions.toml")
        files = [path for name in names for path in (Path(name), *Path().glob(f"*/{name}")) if path.is_file()]
        text = "".join(path.read_text("utf-8", errors="replace") for path in files)
        ktor = re.search(r"\bktor[-.]server[-.]test", text)
        return "ktor" if ktor and "springframework" not in text else "spring"

    def recording(self, folder: Path, environment: dict[str, str], *, in_process: bool = False) -> list[str]:
        """Compile and enable the chosen listener.

        Returns:
            The instrumented build command.
        """
        listener = Listener(self.framework)
        if in_process:
            listener.build(folder, self.classpath, client=self.client())
        else:
            listener.build(folder, self.classpath)
        environment["LESSTESTS_MARKS"] = str(folder / MARKS)
        command = self.launch(folder)
        if in_process and isinstance(self, MavenSuite):
            agent = f'-javaagent:"{folder / "lesstests.jar"}"'
            for i, arg in enumerate(command):
                if arg.startswith("-DargLine="):
                    command[i] = f"{arg} {agent}"
                    break
            else:
                command.append(f"-DargLine={agent}")
        return command

    def runner(self, template: str, out: Path, environment: dict[str, str], before: str | None) -> CommandRunner:
        """Use listener results unless the user supplies a report command.

        Returns:
            The runner for the selected methods.
        """
        if template:
            return super().runner(template, out, environment, before)
        command = "LESSTESTS_MARKS={reports}/marks.jsonl " + self.default_repair(out.resolve())
        return MarkedRunner(command, out / "checked/runs", self.ids, before, environment=environment)


class MavenSuite(JvmSuite):
    """Surefire selects methods by class and name."""

    def launch(self, out: Path) -> list[str]:
        """Enable the listener in the test fork.

        Returns:
            The Maven command.
        """
        return [*self.command, *SERIAL, f"-Dmaven.test.additionalClasspath={out / 'lesstests.jar'}"]

    def default_repair(self, out: Path) -> str:
        """Allow modules without a selected test to finish.

        Returns:
            The Surefire filter command.
        """
        args = [arg for arg in self.launch(out) if not arg.startswith("-Dtest=")]
        return _literal(args) + ' -Dsurefire.failIfNoSpecifiedTests=false -Dtest="$(paste -sd, {file})"'


class GradleSuite(JvmSuite):
    """Gradle uses an init script to filter the test task."""

    def launch(self, out: Path) -> list[str]:
        """Force the test task to run and load the listener.

        Returns:
            The Gradle command.
        """
        return [*self.command, "-I", str(out / "lesstests.gradle"), "--rerun-tasks", "--no-parallel"]

    def default_repair(self, out: Path) -> str:
        """Run with the selected methods.

        Returns:
            The filtered Gradle command.
        """
        jar = _literal([str(out / "lesstests.jar")])
        return f"LESSTESTS_JAR={jar} LESSTESTS_TESTS={{file}} " + _literal([*self.launch(out), "-PlesstestsReplay"])


def _framework(build: str) -> str:
    """Look for a single framework in the root build file.

    Returns:
        The listener name.

    Raises:
        ValueError: If the build does not identify a single framework.
    """
    if build == "maven":
        try:
            root = ET.parse("pom.xml")
            artifacts = {node.text or "" for node in root.findall(".//{*}dependency/{*}artifactId")}
        except (FileNotFoundError, ET.ParseError):
            artifacts = set()
        junit = any(name.startswith("junit-") or name == "junit" for name in artifacts)
        testng = "testng" in artifacts
    else:
        text = next((p.read_text("utf-8") for p in map(Path, ("build.gradle", "build.gradle.kts")) if p.is_file()), "")
        junit, testng = "useJUnitPlatform" in text, "useTestNG" in text
    if junit == testng:
        raise ValueError("Cannot tell which JVM listener to use. Give --runner junit or --runner testng.")
    return "junit" if junit else "testng"


def suite_for(command: list[str], runner: str | None = None, classpath: str | None = None) -> Suite:
    """Recognise the launcher once, before creating any output.

    Returns:
        The adapter for recording and checking this command.

    Raises:
        ValueError: If the command or JVM framework is unclear.
    """
    if runner is not None and runner in WRAPPERS:
        if classpath:
            raise ValueError("--classpath needs a Maven or Gradle command.")
        spec = WRAPPERS[runner]
        if spec.options is not None:
            for arg in command:
                if arg.startswith("-") and arg.partition("=")[0] not in spec.options:
                    raise ValueError(f"Unexpected {runner} option {arg}. Auto supplies recording and repair arguments.")
            if spec.replay.startswith("--") and sum(a.partition("=")[0] == spec.replay for a in command) > 1:
                raise ValueError(f"Give {spec.replay} only once.")
        return WrapperSuite(command, spec)
    name = Path(command[0]).name
    build = runner if runner in ("maven", "gradle") else BUILDS.get(name)
    if runner in Listener.SERVICES or (build and runner in (None, "maven", "gradle")):
        if not build:
            raise ValueError("Give a Maven or Gradle command after --, for example -- ./mvnw test.")
        framework = runner if runner in Listener.SERVICES else _framework(build)
        adapter = MavenSuite if build == "maven" else GradleSuite
        return adapter(command, framework, classpath)
    if classpath:
        raise ValueError("--classpath needs a Maven or Gradle command.")
    python = command[2:] if name == "uv" and command[1:2] == ["run"] else command
    python_name = Path(python[0]).name if python else ""
    if runner == "pytest" or (
        not runner and (python_name in {"pytest", "py.test"} or re.fullmatch(r"python[\d.]*", python_name))
    ):
        return PytestSuite(command)
    args = command
    if name in {"npx", "yarn", "pnpm"} or (name == "npm" and command[1:2] == ["exec"]):
        args = command[1:]
        if args[:1] == ["exec"]:
            args = args[1:]
        if args[:1] in (["--"], ["--no-install"]):
            args = args[1:]
    if args:
        name = runner or Path(args[0]).name
        if name in {"node", "tsx"}:
            split = args.index("--test") if "--test" in args else len(args)
            options, files = args[1:split], args[split + 1 :]
            if (
                not files
                or any(arg.startswith("-") for arg in files)
                or re.search(r"(^|\s)--(test|watch)", " ".join(options))
            ):
                raise ValueError(f"Give explicit test files after {name} --test and only loader options before it.")
            loader = ("--import", "tsx") if name == "tsx" else ()
            return NodeSuite(files, "node", (*loader, *options))
        if name in NODE:
            args = args[1:]
            if (name, args[:1]) in (("vitest", ["run"]), ("playwright", ["test"])):
                args = args[1:]
            return NodeSuite(args, name)
    raise ValueError(
        "Cannot recognise the suite command. Give --runner and a command, for example --runner jest -- jest."
    )
