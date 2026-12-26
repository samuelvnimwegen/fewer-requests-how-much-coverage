"""Record and reduce a suite with one invocation of its own runner."""

import os
import re
import shlex
import socket
import subprocess
import sys
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from lesstests.record.proxy import Address
from lesstests.repair.runner import CommandRunner, PytestIds
from lesstests.repair.study import AloneStudy, RepairReport, Scope
from lesstests.select.selection import Budget, CoverBudget
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.pick import ReductionReport, SuitePicker
from lesstests.suite.watch import MARKS, SuiteJoin, Watch


@dataclass(frozen=True)
class PytestSuite:
    """The pytest command, its standalone marks plugin and its repair command."""

    command: list[str]

    def record(self, watch: Watch, environment: dict[str, str]) -> int:
        """Run the given arguments once with marks enabled only for this process.

        Returns:
            The runner exit code, using the shell convention for signals.
        """
        path = environment.get("PYTHONPATH")
        folder = str(watch.plugin_folder().resolve())
        environment["PYTHONPATH"] = folder + os.pathsep + path if path else folder
        environment["PYTEST_ADDOPTS"] = f"{watch.pytest_arguments} {environment.get('PYTEST_ADDOPTS', '')}"
        process = subprocess.Popen(self.command, env=environment, start_new_session=True)
        CommandRunner.wait(process)
        return process.returncode if process.returncode >= 0 else 128 - process.returncode

    def runner(self, template: str, folder: Path, environment: dict[str, str], before: str | None) -> CommandRunner:
        """Reuse the pytest launcher without the original test paths.

        Returns:
            The runner for the selected node ids.

        Raises:
            ValueError: If a custom launcher needs an explicit repair command.
        """
        if not template:
            if self.command[1:3] == ["-m", "pytest"]:
                launcher = self.command[:3]
            elif Path(self.command[0]).name in {"pytest", "py.test"}:
                launcher = self.command[:1]
            else:
                raise ValueError("Give --repair 'python -m pytest {tests} --junitxml={report}' for a custom launcher.")
            template = shlex.join(launcher) + " {tests} --junitxml={report}"
        if "{report}" not in template or not ("{tests}" in template or "{file}" in template):
            raise ValueError("The --repair command needs {report} and either {tests} or {file}.")
        return CommandRunner(template, folder, PytestIds(), before, environment=environment)


@dataclass(frozen=True)
class AutoRun:
    """One recording, reduction and optional check of a suite."""

    listen: Address
    upstream: Address
    out: Path
    variable: str
    url: bool
    report: bool = False

    def _environment(self, address: Address) -> dict[str, str]:
        value = f"http://{address.host}:{address.port}" if self.url else str(address.port)
        return {**os.environ, self.variable: value}

    def run(self, suite: PytestSuite, budget: Budget | CoverBudget, repair: str | None, before: str | None) -> int:
        """Record once, then use the saved traffic to pick and optionally check tests.

        Returns:
            The suite exit code or one if the checked list is still red.

        Raises:
            ValueError: For invalid settings, an existing run or unusable traffic.
            RuntimeError: When a reset or repair fails.
        """
        if not self.upstream.port:
            raise ValueError("Set --upstream to the API port, from 1 to 65535.")
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", self.variable):
            raise ValueError("Give a valid environment variable name for the API address.")
        direct = self._environment(self.upstream)
        checked = self.out / "checked"
        runner = suite.runner(repair, checked / "runs", direct, before) if repair is not None else None
        try:
            self.out.mkdir(parents=True)
        except FileExistsError as error:
            raise ValueError(
                f"{self.out} already exists. Choose a new --out folder to keep the previous run."
            ) from error
        code = self._record(suite, before)
        marks = self.out / MARKS
        if code and (code != 1 or not marks.is_file()):
            print(f"Suite exited with code {code}. No pick or repair was made.", file=sys.stderr)
            return code
        recording = self._join(marks)
        failed = sum(outcome == "failed" for outcome in recording.outcomes.values())
        if code or failed:
            noun = "test" if failed == 1 else "tests"
            print(f"Suite exited with code {code}. {failed} failed {noun} excluded from the pick.", file=sys.stderr)
        if not recording.calls:
            return 1
        picker = SuitePicker(recording)
        if not picker.tests:
            print("No passing test sent a request through the proxy.", file=sys.stderr)
            return 1
        pick = self.out / "pick"
        summary = picker.reduce([budget], pick, report=self.report)
        kept = pick / f"{budget.label.rstrip('%')}.txt"
        print(ReductionReport(summary).markdown())
        print(f"Pick saved in {kept}")
        if runner is None:
            return code
        study = AloneStudy(recording.tests, kept.read_text("utf-8").splitlines(), Scope(), runner)
        try:
            result = study.repair(checked)
        except RuntimeError as error:
            raise RuntimeError(f"{error}. Check the logs in {runner.folder}.") from error
        print(RepairReport(result).markdown())
        print(f"Checked list saved in {checked / 'repaired.txt'}")
        return code if result["green"] else 1

    def _record(self, suite: PytestSuite, before: str | None) -> int:
        """Run the full suite through the proxy.

        Returns:
            Its exit code.

        Raises:
            ValueError: If the proxy would forward requests to itself.
            RuntimeError: If the reset fails.
        """
        with Watch(self.listen, self.upstream, self.out) as watch:
            proxy = Address(self.listen.host, watch.port)
            if proxy.port == self.upstream.port and (
                proxy.host == "0.0.0.0" or socket.gethostbyname(proxy.host) == socket.gethostbyname(self.upstream.host)
            ):
                raise ValueError("Use different addresses for the proxy (--listen) and the API (--upstream).")
            if before:
                reset = subprocess.Popen(
                    before, shell=True, env=self._environment(self.upstream), start_new_session=True
                )
                if CommandRunner.wait(reset):
                    raise RuntimeError("The --before command failed. The suite did not run.")
            environment = self._environment(proxy)
            print(f"Recording with {self.variable}={environment[self.variable]} into {self.out}", flush=True)
            return suite.record(watch, environment)

    def _join(self, marks: Path) -> SuiteRecording:
        """Match responses to tests and explain missing traffic.

        Returns:
            The joined suite.

        Raises:
            ValueError: If the plugin did not write marks or the tests overlapped.
        """
        if not marks.is_file():
            raise ValueError(
                "No marks.jsonl. Check that the command runs pytest and inherits PYTHONPATH and PYTEST_ADDOPTS."
            )
        join = SuiteJoin.read(marks)
        if any(a.end_ns > b.start_ns for a, b in pairwise(join.marks)):
            raise ValueError("Tests overlapped. Run them one at a time so requests have a single owner.")
        recording = join.run_folder(self.out)
        print(f"{len(recording.calls)} requests in tests, {join.unowned} outside, {join.unanswered} unanswered.")
        if not recording.calls:
            if join.unanswered:
                message = "No test received an answer through the proxy. Check --upstream and the API server."
            else:
                message = (
                    f"No test sent a request through the proxy during its run. Check that tests read {self.variable}."
                )
                if not join.unowned:
                    message += (
                        " Clients that call the app in process, such as FastAPI TestClient, bypass the proxy."
                        " To use the proxy, run an HTTP server and point the client at the proxy address."
                    )
            print(message, file=sys.stderr)
        return recording
