"""Record and reduce a suite with one invocation of its own runner."""

import os
import re
import socket
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path

from lesstests.record.proxy import Address
from lesstests.repair.runner import CommandRunner
from lesstests.repair.study import AloneStudy, RepairReport, Scope
from lesstests.select.selection import Budget, CoverBudget
from lesstests.suite.display import Display
from lesstests.suite.jvm_files import JvmFiles
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.openapi import OpenApiRoutes
from lesstests.suite.pick import ReductionReport, SuitePicker
from lesstests.suite.runners import JvmSuite, NodeSuite, PytestSuite, Suite, WrapperSuite
from lesstests.suite.watch import EXCHANGES, LAYOUT, MARKS, SuiteJoin, Watch


@dataclass(frozen=True)
class AutoRun:
    """One recording, reduction and optional check of a suite."""

    listen: Address
    upstream: Address | None
    out: Path
    variable: str
    url: bool
    report: bool = False
    openapi: str | Path | None = None
    base_path: str | None = None
    scope: Scope = Scope()

    def _environment(self, address: Address | None) -> dict[str, str]:
        if address is None:
            return os.environ.copy()
        host = f"[{address.host}]" if ":" in address.host else address.host
        value = f"http://{host}:{address.port}" if self.url else str(address.port)
        return {**os.environ, self.variable: value}

    def _check_description(self) -> None:
        """Read a description file before the suite runs, so a mistake costs no full run."""
        if self.openapi in (None, "app"):
            return
        path = Path(self.openapi)
        # A URL or a path of the API gives its own error when it is fetched, also before the suite.
        if "://" not in str(self.openapi) and (path.exists() or not self.upstream or not path.is_absolute()):
            OpenApiRoutes.load(path, [], self.base_path)

    def run(self, suite: Suite, budget: Budget | CoverBudget, repair: str | None, before: str | None) -> int:
        """Record once, then use the saved traffic to pick and optionally check tests.

        Returns:
            The suite exit code or one if the checked list is still red.

        Raises:
            ValueError: For invalid settings, an existing run or unusable traffic.
            RuntimeError: When a reset or repair fails.
        """
        joined = self.upstream is None and isinstance(suite, PytestSuite)
        if self.openapi == "app" and not joined:
            raise ValueError("--openapi app needs auto --in-process with pytest.")
        if self.base_path is not None and not self.openapi:
            raise ValueError("--base-path needs --openapi")
        if not self.upstream and isinstance(suite, NodeSuite) and suite.name == "playwright":
            raise ValueError("Playwright needs --upstream. Its runner cannot record in process.")
        if self.upstream and not self.upstream.port:
            raise ValueError("Set --upstream to the API port, from 1 to 65535.")
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", self.variable):
            raise ValueError("Give a valid environment variable name for the API address.")
        direct = self._environment(self.upstream)
        if isinstance(suite, WrapperSuite):
            suite = replace(suite, variable=self.variable, direct=direct.get(self.variable, ""))
        checked = self.out / "checked"
        runner = suite.runner(repair, self.out, direct, before) if repair is not None else None
        if not before:
            self._check_description()
        try:
            self.out.mkdir(mode=0o700, parents=True)
        except FileExistsError as error:
            raise ValueError(
                f"{self.out} already exists. Choose a new --out folder to keep the previous run."
            ) from error
        spec = None
        if self.openapi == "app":
            spec = self.out / "openapi.json"
        elif self.openapi is not None:
            spec = OpenApiRoutes.source(self.openapi, self.out / LAYOUT, self.upstream)
        code = self._record(suite, before)
        root = suite.take_root(self.out) if isinstance(suite, PytestSuite) else None
        wrapper = isinstance(suite, WrapperSuite)
        if wrapper:
            joined = not suite.spec.join
        marks = self.out / (LAYOUT if joined else MARKS)
        if code and isinstance(suite, NodeSuite):
            # The helper already printed the runner error and left the log unfinished.
            status = self.out / f"{MARKS}.status"
            if status.is_file() and status.read_bytes() == b"started\n":
                return code
        if code and (wrapper or not suite.test_failure(code) or not marks.is_file()):
            if wrapper and (not marks.is_file() or not marks.stat().st_size):
                print(suite.spec.hint, file=sys.stderr)
            print(f"Suite exited with code {code}. No pick or repair was made.", file=sys.stderr)
            return code
        if self.openapi == "app" and spec:
            if not spec.is_file() or spec.is_symlink():
                raise ValueError("No description saved for --openapi app. Use a description file instead.")
            print(f"Saved OpenAPI description in {spec}")
        hint = suite.spec.hint if wrapper else suite.hint
        if joined and not marks.is_file():
            raise ValueError(f"No {LAYOUT}. {hint}")
        recording = SuiteRecording.load(marks) if joined else self._join(marks, hint)
        failed = sum(outcome == "failed" for outcome in recording.outcomes.values())
        if code and not failed:
            print(f"Suite exited with code {code} outside a failed test. No pick or repair was made.", file=sys.stderr)
            return code
        if failed:
            noun = "test" if failed == 1 else "tests"
            print(f"Suite exited with code {code}. {failed} failed {noun} excluded from the pick.", file=sys.stderr)
            if isinstance(suite, JvmSuite) and (warning := JvmFiles.stopped_early(Path.cwd(), code)):
                print(warning, file=sys.stderr)
            code = 1
        if not (
            recording.calls or recording.incomplete_requests or recording.unseen_websockets or recording.mixed_rows
        ):
            if wrapper:
                print(hint, file=sys.stderr)
            if not self.upstream:
                print("No HTTP requests recorded for the tests.", file=sys.stderr)
            return 1
        routes = OpenApiRoutes.load(spec, recording.calls, self.base_path) if spec else None
        picker = SuitePicker(recording, openapi=routes)
        if picker.no_requests:
            print(picker.no_request_examples, file=sys.stdout if picker.tests else sys.stderr)
        if not picker.tests:
            source = " through the proxy" if self.upstream else ""
            print(f"No passing test sent a request{source}.", file=sys.stderr)
            return 1
        pick = self.out / "pick"
        summary = picker.reduce([budget], pick, report=self.report, layout=self.out / LAYOUT)
        kept = pick / f"{budget.label.rstrip('%')}.txt"
        print(ReductionReport(summary).markdown())
        if missing := summary.get("missing_picks"):
            raise ValueError(f"{missing[budget.label]} Run lesstests reduce with {self.out / LAYOUT} to try again.")
        print(f"Pick saved in {kept}")
        if runner is None:
            return code
        runner.order, runner.retried = recording.tests, recording.retried
        runner.recorded = SuiteJoin.seconds(self.out / MARKS)
        if isinstance(suite, PytestSuite) and not repair:
            runner.first_missing = suite.explain_missing
            runner.prefix = suite.prefix(recording.tests, root)
        study = AloneStudy(recording.tests, kept.read_text("utf-8").splitlines(), self.scope, runner.trial)
        try:
            result = study.repair(checked)
        except RuntimeError as error:
            raise RuntimeError(f"{error}. Check the logs in {runner.folder}.") from error
        print(RepairReport(result, Display(recording)).markdown())
        print(f"Checked list saved in {checked / 'repaired.txt'}")
        if self.upstream and not before:
            print(RepairReport.NO_RESET)
        return code if result["green"] else 1

    def _record(self, suite: Suite, before: str | None) -> int:
        """Run the full suite with the selected recorder.

        Returns:
            Its exit code.

        Raises:
            ValueError: If the proxy would forward requests to itself.
            RuntimeError: If the reset fails.
        """
        control = 0 if isinstance(suite, WrapperSuite) and suite.spec.control else None
        stack = ExitStack()
        code = None
        try:
            watch = None
            if self.upstream:
                watch = stack.enter_context(Watch(self.listen, self.upstream, self.out, control=control))
            proxy = Address(self.listen.host, watch.port) if watch else None
            if (
                proxy
                and self.upstream
                and proxy.port == self.upstream.port
                and (
                    proxy.host == "0.0.0.0"
                    or socket.gethostbyname(proxy.host) == socket.gethostbyname(self.upstream.host)
                )
            ):
                raise ValueError("Use different addresses for the proxy (--listen) and the API (--upstream).")
            if before:
                reset = subprocess.Popen(
                    before, shell=True, env=self._environment(self.upstream), start_new_session=True
                )
                if CommandRunner.wait(reset):
                    raise RuntimeError("The --before command failed. The suite did not run.")
                self._check_description()
            environment = self._environment(proxy)
            source = f"with {self.variable}={environment[self.variable]}" if proxy else "in process"
            print(f"Recording {source} into {self.out}", flush=True)
            if watch and watch.control_port:
                environment["LESSTESTS_CONTROL_PORT"] = str(watch.control_port)
            # Direct wrappers create their own fresh directory inside the private run folder.
            stage = isinstance(suite, WrapperSuite) and suite.spec.fresh
            folder = self.out.resolve()
            target = folder / "recording" if stage else folder
            if stage and target.exists():
                raise ValueError(f"{target} already exists. The wrapper needs a fresh recording folder.")
            command = suite.recording(target, environment, in_process=proxy is None)
            if self.openapi == "app":
                environment["PYTEST_ADDOPTS"] = "--lesstests-openapi " + environment["PYTEST_ADDOPTS"]
            process = subprocess.Popen(command, env=environment, start_new_session=True)
            CommandRunner.wait(process)
            if stage and target.is_dir():
                for name in (LAYOUT, MARKS, EXCHANGES, f"{MARKS}.status", f"{EXCHANGES}.status"):
                    if (target / name).is_file():
                        (target / name).replace(folder / name)
                try:
                    target.rmdir()
                except OSError:
                    print(f"Kept the wrapper folder at {target}.", file=sys.stderr)
            code = process.returncode if process.returncode >= 0 else 128 - process.returncode
            return code
        finally:
            try:
                stack.close()
            except ValueError as error:
                # Missing control marks must not hide a reset error or the runner's failure code.
                if not isinstance(suite, WrapperSuite) or not suite.spec.control:
                    raise
                if code == 0:
                    raise ValueError(f"{error} {suite.spec.hint}") from error
                if code:
                    print(f"{error} {suite.spec.hint}", file=sys.stderr)

    def _join(self, marks: Path, hint: str) -> SuiteRecording:
        """Match responses to tests and explain missing traffic.

        Returns:
            The joined suite.

        Raises:
            ValueError: If the plugin did not write marks or the tests overlapped.
        """
        if not marks.is_file():
            raise ValueError(f"No marks.jsonl. {hint}")
        join = SuiteJoin.read(marks)
        recording = join.run_folder(self.out)
        print(f"{len(recording.calls)} requests in tests, {join.unowned} outside, {join.unanswered} unanswered.")
        for notice in join.notices(recording):
            print(notice)
        if not self.upstream and join.incomplete:
            print(f"Warning: {join.incomplete} requests have incomplete bodies. See exchanges.jsonl.", file=sys.stderr)
        if self.upstream and not any(call.status is not None for call in recording.calls):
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
