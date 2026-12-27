"""Recognise a suite command and prepare its recording and repair runs."""

import os
import re
import shlex
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from lesstests.privacy import message
from lesstests.repair.runner import PYTEST_CODES, CommandRunner, IdStyle, JUnitIds, PytestIds
from lesstests.suite.watch import LAYOUT, Watch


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


RUNNERS = ("pytest",)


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


def suite_for(command: list[str], runner: str | None = None) -> Suite:
    """Recognise the launcher once, before creating any output.

    Returns:
        The adapter for recording and checking this command.

    Raises:
        ValueError: If the command is unclear.
    """
    name = Path(command[0]).name
    python = command[2:] if name == "uv" and command[1:2] == ["run"] else command
    python_name = Path(python[0]).name if python else ""
    if runner == "pytest" or (
        not runner and (python_name in {"pytest", "py.test"} or re.fullmatch(r"python[\d.]*", python_name))
    ):
        return PytestSuite(command)
    raise ValueError(
        "Cannot recognise the suite command. Give --runner and a command, for example --runner pytest -- ./run-tests."
    )
