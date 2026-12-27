"""Run a list of tests with the suite's own runner and read the red tests from its JUnit report."""

import argparse
import contextlib
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Generator, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import mkdtemp
from types import FrameType
from typing import IO, Any, ClassVar, NoReturn, Protocol

from lesstests.privacy import message, private_file, write_private
from lesstests.repair.loop import OutOfRuns

# The exit code of a wrapper that refuses a repair run. Test runners use low codes and shells use 126 and up.
REFUSED = 78
PYTEST_CODES = {4: "command line usage error", 5: "no tests collected or selected"}
NO_REPORT = "The runner wrote no report. Check --run and the report path."


class RunStoppedError(ValueError):
    """The runner ended before the listed tests did. A missing earlier test can be the cause."""


def refuse(parser: argparse.ArgumentParser, error: Exception, repair: bool) -> NoReturn:
    """End a wrapper with its reason. In a repair run the exit code tells a refusal from a runner that stopped."""
    if not repair or isinstance(error, RunStoppedError):
        parser.error(str(error))
    parser.exit(REFUSED, f"{parser.prog}: error: {error}\n")


class IdStyle(Protocol):
    """How the ids a runner takes show up in its JUnit report."""

    def case(self, test: str) -> tuple[str, str]:
        """Give the class name and the name of the test case a report holds for this test."""
        ...


class PytestIds:
    """Node ids, like `tests/test_pets.py::TestPets::test_add`."""

    def case(self, test: str) -> tuple[str, str]:
        """Turn the file and the classes into a dotted class name.

        Returns:
            The class name and test name, like `tests.test_pets.TestPets` and `test_add`.
        """
        # A parameter id may hold `::` itself, so it is set aside before the split.
        plain, bracket, parameters = test.partition("[")
        head, _, name = plain.rpartition("::")
        file, *classes = head.split("::")
        return ".".join([file.removesuffix(".py").replace("/", "."), *classes]), name + bracket + parameters


class JUnitIds:
    """Ids of the form `Class#method`. The Gradle script changes the hash to a dot."""

    def case(self, test: str) -> tuple[str, str]:
        """Split at the hash.

        Returns:
            The class name and method name.
        """
        class_name, _, method = test.partition("#")
        return class_name, method


ID_STYLES: dict[str, IdStyle] = {"pytest": PytestIds(), "junit": JUnitIds()}


@dataclass(frozen=True, slots=True)
class JUnitReport:
    """One JUnit XML file or a folder of TEST-*.xml reports."""

    path: Path

    def write(self, results: Iterable[tuple[str, str]], retried: Collection[str] = ()) -> None:
        """Write verified JUnit ids and outcomes in the order the runner supplied, and which passed on a retry."""
        suite = ET.Element("testsuite")
        ids = JUnitIds()
        for test, outcome in results:
            owner, name = ids.case(test)
            case = ET.SubElement(suite, "testcase", classname=owner, name=name)
            if outcome != "passed":
                ET.SubElement(case, "skipped" if outcome == "skipped" else "failure")
            elif test in retried:
                ET.SubElement(case, "flakyFailure")
        with private_file(self.path) as file:
            ET.ElementTree(suite).write(file, encoding="unicode")

    def _cases(self) -> Iterator[tuple[str, str, str, bool]]:
        paths = self.path.glob("TEST-*.xml") if self.path.is_dir() else [self.path]
        for path in paths:
            with path.open("rb") as stream:
                for _, element in ET.iterparse(stream):
                    if element.tag == "testcase":
                        outcome = next((k for k in ("error", "skipped", "failure") if element.find(k) is not None), "")
                        flaky = any(element.find(k) is not None for k in ("flakyFailure", "flakyError"))
                        yield element.get("classname") or "", element.get("name") or "", outcome, flaky
                    # Clearing drops output text but leaves the child tag for the enclosing testcase.
                    element.clear()

    def stopped(self) -> bool:
        """Tell if a readable report holds an error or a skip.

        Returns:
            False also when the report is missing or broken.
        """
        try:
            # The list reads to the end, so an error before a broken part does not count.
            return any([outcome in {"error", "skipped"} for _, _, outcome, _ in self._cases()])
        except (OSError, ET.ParseError):
            return False

    @staticmethod
    def _method(class_name: str, name: str, known: Collection[tuple[str, str]]) -> tuple[str, str]:
        """Drop the row from a name that is no test itself.

        Surefire writes factory()[1], many(int)[2] and before 3.0 many{int}[2]. TestNG writes many[1](value).
        Kotlin, Groovy and Spock names can hold brackets of their own, so the end goes first, one part at a time.

        Returns:
            The class name and the name of the method.
        """
        row = re.sub(r"\[\d+\]$", "", name)
        types = re.sub(r"(\([^()]*\)|\{[^{}]*\})$", "", row)
        first = name.partition("(")[0].partition("[")[0]
        # Surefire 2 has no round brackets and writes factory{TestInfo}[1][2] for a test inside a container.
        brace = [first.partition("{")[0]] if "(" not in name else []
        cases = [(class_name, plain) for plain in (row, types, first, *brace)]
        return next((case for case in cases if case in known), (class_name, name))

    def attempts(self, tests: list[str], ids: IdStyle) -> dict[str, dict[str, list[str]]]:
        """List the outcomes per test and per name in the report, in the order of the report.

        Returns:
            An empty outcome for a pass. Surefire notes a failure before a pass inside the case. It comes first here.
        """
        wanted = {ids.case(test): test for test in tests}
        found: dict[str, dict[str, list[str]]] = {}
        for class_name, name, outcome, flaky in self._cases():
            test = wanted.get((class_name, name))
            if test is None and isinstance(ids, JUnitIds):
                test = wanted.get(self._method(class_name, name, wanted))
            if test is not None:
                found.setdefault(test, {}).setdefault(name, []).extend(["failure", outcome] if flaky else [outcome])
        return found

    def retried(self, tests: list[str], ids: IdStyle) -> list[str]:
        """Find the tests that passed only after a retry.

        Pytest writes a case without an outcome for the first try. Other reports can repeat a name for every data
        row, so there an earlier try has to show that it did not pass.

        Returns:
            Those tests, in the order of the report.
        """
        return [
            test
            for test, names in self.attempts(tests, ids).items()
            if not any(outcomes[-1] for outcomes in names.values())
            and any(
                len(outcomes) > 1 if isinstance(ids, PytestIds) else any(outcomes[:-1]) for outcomes in names.values()
            )
        ]

    def outside(self, tests: list[str], order: Iterable[str], ids: IdStyle) -> list[str]:
        """Find the tests of the suite that ran although the list leaves them out.

        Returns:
            Those tests in suite order. A skip does not count, since some runners report every test left out as one.
        """
        listed = {ids.case(test) for test in tests}
        dropped = {case: test for test in order if (case := ids.case(test)) not in listed}
        known = listed | dropped.keys()
        ran = set[tuple[str, str]]()
        try:
            for class_name, name, outcome, _ in self._cases():
                key = class_name, name
                if isinstance(ids, JUnitIds) and key not in known:
                    key = self._method(class_name, name, known)
                if outcome != "skipped":
                    ran.add(key)
        except (OSError, ET.ParseError):
            return []
        return [test for case, test in dropped.items() if case in ran]

    def red(self, tests: list[str], ids: IdStyle, *, strict: bool = False) -> set[str] | None:
        """Read which of the tests did not pass: a failure, an error or a skip.

        A skip counts, since the picked tests all passed in the full suite. One that is skipped alone lost
        something, such as a test it depends on. Strict mode rejects skips, errors and extra tests.

        Returns:
            The red tests, or None when the report is missing, broken or lacks one of the tests.
        """
        wanted = {test: ids.case(test) for test in tests}
        failed: dict[tuple[str, str], bool | None] = dict.fromkeys(wanted.values())
        extra_failure = False
        try:
            for class_name, name, outcome, _ in self._cases():
                if strict and outcome in {"skipped", "error"}:
                    return None
                red = bool(outcome)
                key = class_name, name
                if isinstance(ids, JUnitIds) and key not in failed:
                    key = self._method(class_name, name, failed)
                if key in failed:
                    failed[key] = failed[key] or red
                elif strict or (red and isinstance(ids, JUnitIds) and self.path.is_dir()):
                    return None
                elif outcome in {"error", "failure"}:
                    extra_failure = True
        except (OSError, ET.ParseError):
            return None
        if None in failed.values():
            return None
        failures = {test for test, key in wanted.items() if failed[key]}
        # Keep known failures, but a shared fixture error or ambiguous case cannot prove a green run.
        if not failures and (extra_failure or len(wanted) != len(failed)):
            return None
        return failures


@dataclass(slots=True)
class CommandRunner:
    """Runs a list through a shell command of the user and keeps every run in its own folder.

    The command names its inputs with four marks. `{tests}` becomes the quoted ids, `{file}` a file with one id
    per line, and `{report}` the path where the command must leave a JUnit XML report. Use `{reports}` instead
    for a fresh folder of XML reports. `prefix` leads from the working folder to the folder the ids start from.
    """

    command: str
    folder: Path
    ids: IdStyle
    before: str | None = None
    cwd: Path | None = None
    timeout: float | None = None
    max_runs: int | None = None
    runs: int = 0
    environment: dict[str, str] | None = None
    strict: bool = False
    stopped: bool = field(default=False, init=False)
    refused: str = field(default="", init=False)
    not_counted: list[str] = field(default_factory=list, init=False)
    _code: int = field(default=0, init=False)
    _usable: bool = field(default=False, init=False)
    explain_missing: bool = field(default=False, kw_only=True)
    first_missing: Callable[[int], None] | None = field(default=None, kw_only=True)
    order: list[str] = field(default_factory=list, kw_only=True)
    retried: list[str] = field(default_factory=list, kw_only=True)
    _told: set[str] = field(default_factory=set, init=False)
    prefix: str = field(default="", kw_only=True)
    recorded: float | None = field(default=None, kw_only=True)

    # Linux refuses one argument of 128 KiB or more, and `sh -c` gets the whole command as one.
    ARGUMENT_LIMIT: ClassVar[int] = 128 * 1024

    # Starting the runner is not in the recorded time, so a short recording gets at least this many seconds.
    PATIENCE: ClassVar[float] = 60

    def trial(self, tests: list[str]) -> set[str] | None:
        """Run a list for repair, which looks for missing tests after a run without a result.

        A refused run says nothing about a missing test. One can be bad luck, so the list gets a second try.
        After a usable run, a list that a wrapper refuses is only a failed trial.

        Returns:
            The red tests, or None for no usable report.

        Raises:
            RuntimeError: If a list was refused twice.
        """
        red = self(tests)
        if self.refused and not self._usable:
            red = self._start(tests)
            if self.refused:
                reason = f"{self.refused.rstrip('.')}. See {self._log()}"
                raise RuntimeError(f"The run cannot be used and says nothing about a missing test. {reason}")
        self._usable |= red is not None
        return red

    def __call__(self, tests: list[str]) -> set[str] | None:
        """Run the tests in the given order, after the reset command when there is one. Name a run that does not count.

        Returns:
            The red tests, or None when the run gave no usable report or ran out of time. An empty list has
            no red test and starts nothing, since a runner with no test id would run the whole suite.
        """
        red = self._start(tests)
        if self.refused:
            line = f"Run {self.runs} did not count, exit code {self._code}. {self.refused.rstrip('.')}."
            self.not_counted.append(f"{line} See {self._log()}.")
            print(self.not_counted[-1], file=sys.stderr)
        return red

    def _start(self, tests: list[str]) -> set[str] | None:
        """Run the tests without a line about a run that does not count.

        Returns:
            The red tests or None.

        Raises:
            ValueError: If different test ids have the same name in the report.
            OutOfRuns: If the run limit is reached.
            RuntimeError: If the reset command fails, since no later run could be trusted.
        """
        self.refused = ""
        if not tests:
            return set()
        if self.max_runs is not None and self.runs >= self.max_runs:
            raise OutOfRuns
        names: dict[tuple[str, str], str] = {}
        for test in tests:
            other = names.setdefault(self.ids.case(test), test)
            if other != test:
                raise ValueError(f"The JUnit report cannot distinguish {other!r} from {test!r}. Use unique names.")
        self.runs += 1
        self.stopped = False
        run = self._log().parent
        run.mkdir(mode=0o700, parents=True, exist_ok=True)
        listed, report = run / "tests.txt", run / "report.xml"
        write_private(listed, "".join(f"{test}\n" for test in tests))
        report.unlink(missing_ok=True)
        marks: dict[str, str] = {}
        if "{tests}" in self.command:
            marks["tests"] = shlex.join([self.prefix + test for test in tests])
        if "{file}" in self.command:
            marks["file"] = shlex.quote(str(listed.resolve()))
        if "{report}" in self.command:
            marks["report"] = shlex.quote(str(report.resolve()))
        if "{reports}" in self.command:
            report = Path(mkdtemp(prefix="reports-", dir=run))
            marks["reports"] = shlex.quote(str(report.resolve()))

        # One pass, so a test id that holds the text of a mark is never filled in itself.
        command = re.sub(r"\{(tests|file|reports?)\}", lambda match: marks[match.group(1)], self.command)
        if len(os.fsencode(command)) >= self.ARGUMENT_LIMIT:
            script = run / "command.sh"
            write_private(script, command + "\n")
            command = f"sh {shlex.quote(str(script.resolve()))}"
        with private_file(run / "output.txt") as log:
            if self.before:
                reset = self._shell(self.before, log)
                if reset is None:
                    self._timeout(log, "reset command")
                if reset != 0:
                    raise RuntimeError(f"The reset command failed, see {run}")

            # A nonzero exit can still leave a usable report for failed tests.
            late = threading.Timer(max(self.recorded or 0, self.PATIENCE), self._late, [run / "output.txt"])
            late.daemon = True
            if self.recorded is not None:
                late.start()
            try:
                code = self._shell(command, log)
            finally:
                late.cancel()
            if code is None:
                self._timeout(log, "runner")
                return None
            self._code = code
        red = self.result(report, tests, code)
        if red is None and code in (126, 127, REFUSED) and not report.is_file():
            lines = self._log().read_text("utf-8", "replace").split("\n")
            self.refused = message(next((line for line in reversed(lines) if line.strip()), f"Exit code {code}"))
        elif red is None and isinstance(self.ids, PytestIds) and code in PYTEST_CODES:
            self.refused = f"Pytest exited with code {code} ({PYTEST_CODES[code]})"
        written = any(report.glob("TEST-*.xml")) if report.is_dir() else report.exists()
        if self.explain_missing and not written and not self.refused:
            with self._log().open("a", encoding="utf-8") as log:
                self._explain(log, NO_REPORT)
        if red is None and self.runs == 1 and self.first_missing:
            self.first_missing(code)
        return red

    def _late(self, output: Path) -> None:
        """Say that a run may hang. A list holds no more tests than the recording did."""
        print(
            f"This run already takes longer than the recording ({self.recorded:.0f} s). A connection, thread or "
            f"process that stays open can cause this. Output: {output}. Stop it with Ctrl+C.",
            file=sys.stderr,
            flush=True,
        )

    def _timeout(self, log: IO[str], name: str) -> None:
        unit = "second" if self.timeout == 1 else "seconds"
        self._explain(log, f"The {name} timed out after {self.timeout:g} {unit}. Raise --timeout to allow more time.")

    def _explain(self, log: IO[str], message: str) -> None:
        """Keep the reason for a missing result with the output the runner already wrote."""
        print(f"\n{message}", file=log)
        print(f"{message} See {self._log()}.", file=sys.stderr)

    def _log(self) -> Path:
        return self.folder / f"run-{self.runs:03d}" / "output.txt"

    def result(self, report: Path, tests: list[str], code: int) -> set[str] | None:
        """Read a completed run.

        Returns:
            The red tests or None for an unusable report.

        Raises:
            RuntimeError: If tests of `order` ran that the list leaves out, since every later run would do the same.
        """
        if extra := JUnitReport(report).outside(tests, self.order, self.ids):
            more = f" and {len(extra) - 1} more" if len(extra) > 1 else ""
            raise RuntimeError(
                f"The runner also ran {message(repr(extra[0]))}{more}, not in the list, so nothing was checked alone. "
                "Look for a path or filter in the command or the runner settings that adds tests"
            )
        red = JUnitReport(report).red(tests, self.ids, strict=self.strict)
        if red is not None:
            red = self.after_retries(red, JUnitReport(report).retried(tests, self.ids), code)
            ran = list(JUnitReport(report).attempts(tests, self.ids))
            if ran != tests and not report.is_dir():
                self._once("The runner used another order than the list, which holds the tests in recorded order.")
        self.stopped = red is None and JUnitReport(report).stopped()
        if code and red == set():
            self.refused = (
                f"The command ended with code {code} although all requested tests passed. "
                "If a coverage limit caused this, turn it off for this command"
            )

            # More tests can lift a coverage limit, so a search would bring back tests that no test needs.
            self._usable = False
            return None
        return red

    def _once(self, text: str) -> None:
        """Print a line about the suite only for the first run that shows it."""
        if text not in self._told:
            self._told.add(text)
            print(text, file=sys.stderr)

    def after_retries(self, red: set[str], passed: list[str], code: int) -> set[str]:
        """Judge the tests that passed only after a retry.

        A retry that the full run did not need can hide that a dropped test is missing. `retried` holds the others.

        Returns:
            The red tests with the first kind and without the second.
        """
        for test in passed:
            if test in red and code:
                # Then a data row with the same name failed.
                continue
            name = message(test)
            if test in self.retried:
                red = red - {test}
                self._once(f"{name} needed a retry, as in the full run. It is flaky and does not count as red.")
            else:
                red = red | {test}
                self._once(
                    f"{name} passed only after a retry. The recording shows no retry for it, so it counts as red."
                )
        return red

    def _shell(self, command: str, log: IO[str]) -> int | None:
        """Run one shell command in its own process group and wait for it.

        Returns:
            The exit code, or None when it ran out of time. Then the whole group is killed, so no test
            process lives on into the next run.
        """
        try:
            return self.run(command, self.timeout, cwd=self.cwd, env=self.environment, log=log)
        except subprocess.TimeoutExpired:
            return None

    @staticmethod
    def run(
        command: str | list[str],
        timeout: float | None = None,
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        log: IO[str] | None = None,
    ) -> int:
        """Run a command in its own session and stop the group on interruption or timeout.

        A text goes to the shell and a list does not.

        Returns:
            The exit code.

        Raises:
            KeyboardInterrupt: After stopping the group on Ctrl+C, SIGTERM or a closed terminal.
            TimeoutExpired: After stopping the group.
        """
        with CommandRunner._ended_like_ctrl_c() as started:
            process = subprocess.Popen(
                command,
                shell=isinstance(command, str),
                cwd=cwd,
                env=env,
                stdout=log,
                stderr=log and subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                started()
                return process.wait(timeout)
            except subprocess.TimeoutExpired:
                CommandRunner._stop(process)
                raise
            except KeyboardInterrupt:
                CommandRunner._interrupt(process)
                raise

    @staticmethod
    @contextlib.contextmanager
    def _ended_like_ctrl_c() -> Generator[Callable[[], None], None, None]:
        """Raise KeyboardInterrupt for the signals that would end only this process and not the command's session.

        Yields:
            A function to call when the command can be stopped. Until then a signal waits.

        Raises:
            KeyboardInterrupt: For a signal that came while the command could not start.
        """
        changed = dict[signal.Signals, Any]()
        waiting: list[int] | None = []
        if threading.current_thread() is threading.main_thread():
            # Under nohup SIGHUP is ignored on purpose and stays so.
            wanted = {
                signal.SIGINT: signal.default_int_handler,
                signal.SIGTERM: signal.SIG_DFL,
                signal.SIGHUP: signal.SIG_DFL,
            }
            changed = {number: old for number, old in wanted.items() if signal.getsignal(number) is old}

        def end(number: int, _frame: FrameType | None) -> None:
            if waiting is not None:
                waiting.append(number)
                return
            if number != signal.SIGINT:
                # Shell and kernel can both report one closed terminal. The second must not cut the cleanup short.
                for other in changed.keys() - {signal.SIGINT}:
                    signal.signal(other, signal.SIG_IGN)
            raise KeyboardInterrupt

        def started() -> None:
            nonlocal waiting
            early, waiting = waiting, None
            if early:
                end(early[0], None)

        for number in changed:
            signal.signal(number, end)
        try:
            yield started
        finally:
            for number, old in changed.items():
                signal.signal(number, old)
            if waiting:
                raise KeyboardInterrupt

    @staticmethod
    def _interrupt(process: subprocess.Popen[bytes]) -> None:
        """Give fixtures time to clean up, even if the shell exits before its children."""
        try:
            for sig, seconds in ((signal.SIGINT, 10), (signal.SIGTERM, 2)):
                os.killpg(process.pid, sig)
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    process.poll()
                    os.killpg(process.pid, 0)
                    time.sleep(0.05)
        except ProcessLookupError:
            process.wait()
            return
        except KeyboardInterrupt:
            pass
        CommandRunner._stop(process)

    @staticmethod
    def _stop(process: subprocess.Popen[bytes]) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
