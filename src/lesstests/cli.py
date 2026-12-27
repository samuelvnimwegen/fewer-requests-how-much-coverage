"""The `lesstests` command line: one class per subcommand."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
import traceback
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Never, Protocol

from lesstests.privacy import message as safe_message
from lesstests.privacy import write_private

if TYPE_CHECKING:
    from lesstests.bench.benchmark import BenchRun
    from lesstests.cases.run import RecordingCases
    from lesstests.coverage.code import RecordingCode
    from lesstests.coverage.jacoco import JaCoCo
    from lesstests.coverage.restcov import RestCov, SuiteCoverage
    from lesstests.record.proxy import Address
    from lesstests.record.recorded_test import RecordedTest
    from lesstests.record.recording_storage import Recording
    from lesstests.select.prerequisites import Prerequisites
    from lesstests.select.selection import Budget, CoverBudget, CoverOptions


class Command(Protocol):
    """One subcommand of the command line."""

    name: str
    help: str

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the command's arguments."""
        ...

    def run(self, args: argparse.Namespace) -> None:
        """Do the work."""
        ...


class EnvFile:
    """A file of `NAME=value` lines, such as the OAuth credentials a live suite reads. It never lands in a recording."""

    @staticmethod
    def add_argument(parser: argparse.ArgumentParser) -> None:
        """Declare `--env-file`."""
        parser.add_argument("--env-file", type=Path, help="NAME=value lines the tests read, such as OAuth credentials")

    @staticmethod
    def read(path: Path | None) -> dict[str, str]:
        """Read the file. Blank lines and lines that start with `#` count for nothing.

        Returns:
            The variables, or none when no file was given.
        """
        if path is None:
            return {}
        found = {}
        # An editor may save a byte order mark, and a shell file may write `export NAME=value`.
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            stripped = line.strip().removeprefix("export ")
            if stripped and not stripped.startswith("#") and "=" in stripped:
                name, value = stripped.split("=", 1)
                found[name.strip()] = value.strip().strip('"').strip("'")
        return found


class RestCovOption:
    """The `--restcov` argument, and RESTCov pointed at the API description a recording's facts name."""

    @staticmethod
    def add_argument(parser: argparse.ArgumentParser) -> None:
        """Declare `--restcov`, which falls back to `LESSTESTS_RESTCOV`."""
        parser.add_argument(
            "--restcov",
            type=Path,
            default=os.environ.get("LESSTESTS_RESTCOV"),
            help="path to RESTCov's restcov.py, or set LESSTESTS_RESTCOV",
        )

    @staticmethod
    def restcov(args: argparse.Namespace, meta: dict[str, Any]) -> RestCov:
        """Build RESTCov for the description and base path in the facts.

        Returns:
            RESTCov, ready to measure.

        Raises:
            SystemExit: If no path to RESTCov was given.
        """
        from lesstests.coverage.restcov import RestCov

        if args.restcov is None:
            raise SystemExit("Give --restcov or set LESSTESTS_RESTCOV to the path of RESTCov's restcov.py")
        return RestCov(Path(args.restcov).resolve(), Path(meta["spec"]), base_path=meta.get("restcov_base_path"))


class JaCoCoOption:
    """The `--jacoco` argument: the lib folder of a JaCoCo release, for server code coverage."""

    @staticmethod
    def add_argument(parser: argparse.ArgumentParser) -> None:
        """Declare `--jacoco`, which falls back to `LESSTESTS_JACOCO`."""
        parser.add_argument(
            "--jacoco",
            type=Path,
            default=os.environ.get("LESSTESTS_JACOCO"),
            help="the folder with jacocoagent.jar and jacococli.jar, or set LESSTESTS_JACOCO",
        )

    @staticmethod
    def jacoco(args: argparse.Namespace) -> JaCoCo:
        """Find JaCoCo.

        Returns:
            JaCoCo, ready to use.

        Raises:
            SystemExit: If no folder was given or a jar is missing.
        """
        from lesstests.coverage.jacoco import JaCoCo

        if args.jacoco is None:
            raise SystemExit("Give --jacoco or set LESSTESTS_JACOCO to the lib folder of a JaCoCo release")
        try:
            return JaCoCo.at(Path(args.jacoco))
        except ValueError as error:
            raise SystemExit(str(error)) from error

    @classmethod
    def recording_code(
        cls, args: argparse.Namespace, recording: Recording, *, check: bool = True
    ) -> RecordingCode | None:
        """Build the code coverage of a recording and optionally check it against JaCoCo.

        Returns:
            The code coverage, or None when the recording has none.
        """
        if not recording.has_code_coverage:
            return None
        from lesstests.coverage.code import RecordingCode
        from lesstests.subject.subjects import SuiteCatalog

        subject = SuiteCatalog.recorded(recording.meta())
        code = RecordingCode.of(recording, cls.jacoco(args), subject.server_code)
        if check and code is not None:
            code.check()
        return code


class Progress:
    """Console lines for the long running steps."""

    @staticmethod
    def recorded(number: int, total: int, record: RecordedTest) -> None:
        """Print one recorded test."""
        name = safe_message(record.test.id)
        print(f"[{number}/{total}] {record.outcome.value:7} {record.requests:3} requests  {name}", flush=True)

    @staticmethod
    def benched(run: BenchRun) -> None:
        """Print one benchmark run."""
        print(
            f"round {run.round:2} {run.version:15} {run.seconds:7.1f} s  {run.requests:4} requests  "
            f"{len(run.coverage)} items",
            flush=True,
        )


class RecordCommand:
    """Runs every test of a suite alone through the proxy and stores the exchanges."""

    name = "record"
    help = "record every test of a suite alone, through the proxy"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the project, suite and output folder."""
        from lesstests.subject.subjects import SUBJECTS

        parser.add_argument("--subject", default="petstore", choices=sorted(SUBJECTS))
        parser.add_argument("--project", type=Path, required=True, help="the Maven or Gradle project of the subject")
        parser.add_argument("--suite", required=True, help="suite name, like single-agent or multi-agent")
        parser.add_argument("--out", type=Path, required=True, help="the recording folder")
        parser.add_argument("--only", help="record only the tests whose id matches this regular expression")
        parser.add_argument(
            "--compact-testng", action="store_true", help="zip the TestNG site of each passing test after recording"
        )
        parser.add_argument(
            "--code-coverage", action="store_true", help="run the server with the JaCoCo agent and keep a dump per test"
        )
        parser.add_argument("--app-memory-mib", type=int, help="limit the application container to this many MiB")
        parser.add_argument("--database-memory-mib", type=int, help="limit the database container to this many MiB")
        parser.add_argument("--test-heap-mib", type=int, help="limit each test JVM heap to this many MiB")
        JaCoCoOption.add_argument(parser)
        EnvFile.add_argument(parser)

    def run(self, args: argparse.Namespace) -> None:
        """Prepare the project, start the service and record.

        Raises:
            SystemExit: If code coverage was asked for a subject without a server the tool runs.
        """
        from lesstests.record.discovery import ResumeDiscovery
        from lesstests.record.recording_storage import Recording
        from lesstests.record.test_recorder import Recorder
        from lesstests.subject.java import JUnitSuite
        from lesstests.subject.resources import MemoryLimits
        from lesstests.subject.subjects import Runners, SuiteCatalog

        subject = SuiteCatalog.subject(args.subject, args.suite)
        jacoco = JaCoCoOption.jacoco(args) if args.code_coverage else None
        if jacoco is not None and subject.server_code is None:
            raise SystemExit(f"{subject.name} has no JVM server the tool can attach JaCoCo to")
        project = args.project.resolve()
        recording = Recording(args.out.resolve())
        limits = MemoryLimits(args.app_memory_mib, args.database_memory_mib, args.test_heap_mib)
        recording.check_memory(limits.facts())
        overlays = subject.overlays(project, args.suite)
        built = subject.toolchain.project(project, recording.project_folder, overlays)
        connection = subject.connect(EnvFile.read(args.env_file), jacoco)
        verify = limits.apply(connection)
        package = SuiteCatalog.source(subject, args.suite).package
        suite = subject.toolchain.suite(built, package, connection.settings)
        reset = subject.reset_policy
        meta = {
            "subject": subject.name,
            "suite": args.suite,
            "package": package,
            "project": str(project),
            "spec": str(subject.spec_path(project, built.workdir)),
            "restcov_base_path": subject.restcov_base_path,
            **subject.meta(),
        }
        if limits.facts():
            meta["memory_limits"] = limits.facts()
        pattern = re.compile(args.only) if args.only is not None else None
        if pattern is not None:
            meta["only"] = args.only
        finished = False
        if recording.has_meta and recording.meta().get("finished"):
            found = ResumeDiscovery.tests(project, built, overlays, suite, recording)
            if found is not None:
                if pattern is not None:
                    found = [test for test in found if pattern.search(test.id)]
                recording.check_resume({**meta, **reset.facts(), **connection.code.facts()}, found)
                finished = (
                    not recording.pending(found, reset)
                    and recording.complete(found, connection.code)
                    and (isinstance(suite, JUnitSuite) or ResumeDiscovery.matches(project, built, overlays))
                )
        if not finished:
            print(f"Compiling a copy of {project} ...", flush=True)
            built.prepare()
            if limits.test_heap is not None:
                connection.settings.heap_arguments(built.jvm_arguments)
            runner = Runners.of(subject, built, recording.folder / "testng", connection.settings)
            runner.compact_testng = args.compact_testng
            recorder = Recorder(
                suite,
                runner,
                connection.service,
                connection.proxy,
                recording,
                reset,
                connection.code,
                subject.redo_skipped,
                verify,
            )
            tests = None if pattern is None else [test for test in suite.tests() if pattern.search(test.id)]
            recorder.run(meta, Progress.recorded, tests)
        skipped = recording.skipped()
        if skipped:
            names = (safe_message(test.id) for test in skipped)
            print(f"{len(skipped)} tests are still skipped:", *names, sep="\n  ", flush=True)

        # Only counting needs the class files, so they come out of the image once the tests ran.
        connection.code.classes(recording.classes_folder)


class RerunCommand:
    """Runs the tests of a recording again, each alone, in a given order under one reset policy."""

    name = "rerun"
    help = "run the tests of a recording again in a given order, resetting the service by a policy"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, the new run's folder, the policy and the order."""
        from lesstests.record.policies import ResetPolicies

        parser.add_argument("--recording", type=Path, required=True, help="a folder made by `lesstests record`")
        parser.add_argument("--out", type=Path, required=True, help="a new folder for the run")
        parser.add_argument("--policy", default="every-test", choices=sorted(ResetPolicies.CHOICES))
        parser.add_argument(
            "--write",
            action="append",
            default=[],
            type=ResetPolicies.write,
            metavar="'METHOD /PATH'",
            help="a request that writes although its method is safe, like 'GET /reset'. May repeat",
        )
        parser.add_argument("--order", type=Path, help="one test id per line, by default every recorded test by id")
        parser.add_argument("--seed", type=int, help="shuffle the order with this seed")
        EnvFile.add_argument(parser)

    def run(self, args: argparse.Namespace) -> None:
        """Run the tests and print what the resets cost.

        Raises:
            SystemExit: If the new run would land inside the recording, or the order names a test it lacks.
        """
        from lesstests.record.recording_storage import Recording
        from lesstests.rerun.order import RunOrder
        from lesstests.rerun.run import PolicyRun

        recording = Recording(args.recording.resolve())
        out = Recording(args.out.resolve())
        if out.folder.is_relative_to(recording.folder):
            raise SystemExit("Choose an --out folder outside the recording")
        order = RunOrder.load(args.order) if args.order is not None else RunOrder.of(recording)
        unknown = [test.id for test in order.tests if not recording.has(test)]
        if unknown:
            raise SystemExit(f"The recording has no test {', '.join(unknown)}")
        if args.seed is not None:
            order = order.shuffled(args.seed)
        writes = frozenset(args.write)
        log = PolicyRun(recording, out, args.policy, writes).run(order, EnvFile.read(args.env_file), Progress.recorded)
        print(f"{log.policy}: {len(order.tests)} tests, {len(log.resets)} resets, {log.seconds:.1f} s", flush=True)


class CompareCommand:
    """Compares two runs test by test: outcome, requests with their statuses, and answer bodies."""

    name = "compare"
    help = "compare two runs of the same tests, leaving out the answer fields two reference runs disagree on"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the two runs, the two reference runs and the output file."""
        parser.add_argument("--base", type=Path, required=True, help="the run to compare against")
        parser.add_argument("--other", type=Path, required=True, help="the run to compare")
        parser.add_argument(
            "--noise", type=Path, nargs=2, metavar=("FIRST", "SECOND"), help="two runs of the base arm in one order"
        )
        parser.add_argument("--out", type=Path, help="write the full comparison to this JSON file")

    def run(self, args: argparse.Namespace) -> None:
        """Compare and print the counts.

        Raises:
            SystemExit: If a folder holds no records, which mostly means a typo in its path.
        """
        from lesstests.record.recording_storage import Recording
        from lesstests.rerun.compare import NoiseFields, RunComparison

        paths = [args.base, args.other, *(args.noise or ())]
        empty = [str(path) for path in paths if not any(Recording(path).tests_folder.glob("*.json"))]
        if empty:
            raise SystemExit(f"No records in {', '.join(empty)}")
        noise = NoiseFields.between(*(Recording(path) for path in args.noise)) if args.noise else NoiseFields()
        comparison = RunComparison.of(Recording(args.base), Recording(args.other), noise)
        print(json.dumps(comparison.counts()), flush=True)
        for difference in comparison.differences:
            print(f"  {safe_message(difference.test)}", flush=True)
        if comparison.error_bodies:
            print("Only the body of a server error differs:", flush=True)
        for difference in comparison.error_bodies:
            print(f"  {safe_message(difference.test)}", flush=True)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            write_private(args.out, json.dumps(comparison.to_dict(), indent=1))


class WatchCommand:
    """Record the traffic of a whole suite run of any framework."""

    name = "watch"
    help = "run a proxy in front of the API and write every request and answer of a suite run"

    @staticmethod
    def address(text: str) -> Address:
        """Read `host:port`, or a port alone for this machine.

        Returns:
            The address.

        Raises:
            argparse.ArgumentTypeError: If the address lacks a valid port.
        """
        from ipaddress import IPv6Address

        from lesstests.record.proxy import Address

        host, _, port = text.rpartition(":")
        if host.startswith("[") and host.endswith("]"):
            try:
                host = str(IPv6Address(host[1:-1]))
            except ValueError as error:
                raise argparse.ArgumentTypeError(f"Invalid IPv6 address in {text!r}") from error
        elif ":" in host:
            raise argparse.ArgumentTypeError(f"Use brackets for IPv6, for example [::1]:8080, got {text!r}")
        if not port.isdecimal() or int(port) > 65535 or "/" in host:
            raise argparse.ArgumentTypeError(f"Expected a port from 0 to 65535 or host:port, got {text!r}")
        return Address(host or "127.0.0.1", int(port))

    @staticmethod
    def _build_result(folder: Path) -> str:
        """Save the build exit code even in a shell with errexit enabled.

        Returns:
            The shell commands to append to the build.
        """
        status = folder / "build.status"
        status.unlink(missing_ok=True)
        return (
            " && lesstests_code=0 || lesstests_code=$?; "
            f'(umask 077 && echo "$lesstests_code" > {shlex.quote(str(status))} && exit "$lesstests_code")'
        )

    @classmethod
    def _show_builds(cls, folder: Path, *agent: str) -> None:
        """Print both builds with the command that saves their exit code."""
        from lesstests.suite.jvm import SERIAL

        result = cls._build_result(folder)
        fork, serial = SERIAL
        jar = f"-Dmaven.test.additionalClasspath={shlex.quote(str(folder / 'lesstests.jar'))}"
        script = shlex.quote(str(folder / "lesstests.gradle"))
        for build in (["mvn", "test", fork, *agent, jar, serial], ["./gradlew", "-I", script, "test", "--rerun-tasks"]):
            print(f"LESSTESTS_MARKS={shlex.quote(str(folder / 'marks.jsonl'))} {' '.join(build)}{result}", flush=True)

    @classmethod
    def _sbt(cls, folder: Path, options: str = "") -> str:
        """Run ScalaTest in JVMs of its own, one after another, so that each loads the agent.

        A client of sbt 2 joins these commands into one, and its plain `test` leaves out suites that passed before.

        Returns:
            The recording command for sbt.

        Raises:
            SystemExit: If the path holds a space.
        """
        # The start script of sbt splits this variable at each space and keeps any quotes.
        if re.search(r"\s", str(folder)):
            raise SystemExit(f"sbt cannot load an agent from a path with a space. Choose another --out than {folder}.")
        agent = shlex.quote(f"-javaagent:{folder / 'lesstests.jar'}{options}")
        return (
            f"LESSTESTS_MARKS={shlex.quote(str(folder / 'marks.jsonl'))} JAVA_TOOL_OPTIONS={agent} "
            "sbt --server 'set every fork := true' 'set every testForkedParallel := false' 'testOnly *'"
            + cls._build_result(folder)
        )

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the two addresses and the run folder."""
        parser.add_argument("--listen", type=self.address, help="the port the tests call, or 0 for a free port")
        parser.add_argument(
            "--service",
            nargs=3,
            action="append",
            metavar=("NAME", "LISTEN", "UPSTREAM"),
            help="repeat for each API instead of --listen and --upstream",
        )
        parser.add_argument("--control", type=int, help="local port for test marks, or 0 for a free port")
        parser.add_argument(
            "--upstream",
            help="API port, host:port, https://host[:port][/base] or any-local for changing loopback ports",
        )
        parser.add_argument("--upstream-ca", type=Path, help="PEM file of trusted CA certificates for HTTPS")
        parser.add_argument("--out", type=Path, required=True, help="the run folder")
        parser.add_argument(
            "--runner",
            choices=("pytest", "jest", "vitest", "mocha", "playwright", "node", "junit", "testng", "scalatest"),
            default="pytest",
            help="show its command",
        )
        parser.add_argument("--classpath", help="runner jars for javac, by default from Maven or Gradle")
        parser.add_argument("--workers", type=int, help="give each local test worker its own proxy port")
        parser.add_argument("--url-env", help="base URL variable for parallel runs (default API_URL)")
        clients = ("spring", "ktor")
        parser.add_argument("--in-process", nargs="?", const="spring", choices=clients, help="record without a proxy")

    def run(self, args: argparse.Namespace) -> None:
        """Say how to start the tests once the proxy is listening.

        Raises:
            SystemExit: If the upstream port is zero or the proxy would forward requests to itself.
            ValueError: If the upstream address or CA option is invalid.
        """
        from lesstests.record.proxy import Address
        from lesstests.record.upstream import HttpsUpstream
        from lesstests.suite.layout import SERVICE
        from lesstests.suite.watch import MARKS, Watch

        if args.service and (args.workers is not None or args.in_process):
            raise SystemExit("Use --service without --workers or --in-process.")
        if args.in_process:
            from lesstests.suite.jvm import Listener, MavenAgent

            proxy_options = (args.listen, args.upstream, args.upstream_ca, args.control, args.workers, args.url_env)
            jvm = ("junit", "testng", "scalatest")
            if args.runner not in jvm or any(value is not None for value in proxy_options):
                raise SystemExit("Use --in-process with --runner junit, testng or scalatest and no proxy addresses.")
            folder = args.out.resolve()
            options = [] if args.runner == "scalatest" else MavenAgent(folder / "lesstests.jar").add([])
            Listener(args.runner).build(args.out, args.classpath, client=args.in_process)
            if args.runner == "scalatest":
                print(self._sbt(folder, "=calls"), flush=True)
                return
            self._show_builds(folder, *map(shlex.quote, options))
            return
        if args.service and (args.listen is not None or args.upstream is not None):
            raise SystemExit("Use --service instead of --listen and --upstream.")
        endpoints: dict[str, tuple[Address, Address | HttpsUpstream | None]] = {}
        for name, local, target in args.service or [("", args.listen, args.upstream)]:
            if not local or not target:
                raise SystemExit("Set --listen and --upstream for a proxy.")
            if args.service and (not SERVICE.fullmatch(name) or name in endpoints):
                raise SystemExit("Use unique service names with letters, digits, underscores or dashes.")
            try:
                listen = self.address(local) if args.service else local
                if not args.service and target == "any-local":
                    endpoints[name] = listen.loopback(), None
                    continue
                upstream = (
                    HttpsUpstream(target, args.upstream_ca)
                    if target.lower().startswith("https://")
                    else self.address(target)
                )
            except argparse.ArgumentTypeError as error:
                raise ValueError(str(error)) from error
            if not upstream.port:
                raise SystemExit("Set --upstream to the port your API listens on, from 1 to 65535.")
            endpoints[name] = listen, upstream
        if args.upstream_ca and not any(isinstance(up, HttpsUpstream) for _, up in endpoints.values()):
            raise ValueError("--upstream-ca requires an HTTPS upstream.")
        fixed = [addr for addr, _ in endpoints.values() if addr.port]
        if len(set(fixed)) != len(fixed):
            raise ValueError("Use distinct listen addresses or port 0 for each service.")
        if args.control is not None:
            from lesstests.suite.control import Control

            Control.validate_port(args.control)
            if any(
                addr.port == args.control and addr.host.lower() in {"localhost", "127.0.0.1", "0.0.0.0"}
                for addr in fixed
            ):
                raise ValueError("Use different ports for --control and --listen.")
        listeners = {addr for addr, _ in endpoints.values()}
        if any(Address(up.host, up.port) in listeners for _, up in endpoints.values() if up is not None):
            raise SystemExit("Use different addresses for the proxy (--listen) and the API (--upstream).")
        if args.control is not None and args.workers is not None:
            raise SystemExit("Use --control for a serial run without --workers.")
        if args.workers is not None and args.runner not in ("pytest", "jest", "vitest"):
            raise SystemExit("Use --workers only with pytest, jest or vitest.")
        if args.workers is not None and not 1 <= args.workers < 65535:
            raise SystemExit("Set --workers to a positive number that leaves a port for the main process.")
        if args.url_env is not None and (not args.workers or not re.fullmatch(r"[a-zA-Z_]\w*", args.url_env)):
            raise SystemExit("Use --url-env with --workers and a variable name such as API_URL.")
        if args.runner in ("junit", "testng", "scalatest"):
            from lesstests.suite.jvm import Listener

            Listener(args.runner).build(args.out, args.classpath)
        first, *others = endpoints
        watch = Watch(
            *endpoints[first],
            args.out,
            args.workers or 0,
            args.url_env or "API_URL",
            control=args.control,
            service=first,
        )
        for name in others:
            watch.add_service(name, *endpoints[name])

        def ready() -> None:
            if args.service:
                for name, url in watch.service_urls.items():
                    print(f"{name}: {url}")
                print(
                    f"Point each client at its URL. Calls to other addresses are invisible. Recording into {args.out}."
                )
            else:
                host = f"[{args.listen.host}]" if ":" in args.listen.host else args.listen.host
                print(f"Recording {host}:{watch.port} into {args.out}. Stop with Ctrl-C after the suite.")
            if watch.control_port:
                print(
                    f"POST test id to http://127.0.0.1:{watch.control_port}/start then /passed, /failed or /skipped.",
                    flush=True,
                )
                return
            if args.runner == "scalatest":
                print(self._sbt(args.out.resolve()), flush=True)
                return
            if args.runner in ("junit", "testng"):
                self._show_builds(args.out.resolve())
                return
            if args.runner != "pytest":
                script = str(watch.plugin_folder() / "run.cjs")
                marks = str((args.out / MARKS).resolve())
                command = ["node", script, args.runner, "--marks", marks]
                if args.workers:
                    command.extend(["--urls", ",".join(watch.urls), "--url-env", args.url_env or "API_URL"])
                print(shlex.join(command), flush=True)
                return
            print(f"With lesstests installed:\n{watch.installed_pytest}")
            folder = shlex.quote(str(watch.plugin_folder()))
            print("Without lesstests in the suite environment:")
            print(f"PYTHONPATH={folder} python -m pytest {watch.pytest_arguments}", flush=True)

        watch.serve(ready)


class AutoCommand:
    """Record a suite, pick tests and optionally check the pick."""

    name = "auto"
    help = "record and reduce an API suite in one command, with optional repair"
    # Options that only reduce has.
    _later = ("--budgets", "--keep", "--looks")

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the proxy, runner and reduction options."""
        from lesstests.suite.runners import RUNNERS

        parser.add_argument("--listen", type=WatchCommand.address, help="proxy address, default a free port")
        source = parser.add_mutually_exclusive_group()
        source.add_argument("--upstream", type=WatchCommand.address, help="API port or host:port")
        source.add_argument("--in-process", action="store_true", help="record calls within the suite without a proxy")
        parser.add_argument("--out", type=Path, required=True, help="a new run folder")
        target = parser.add_mutually_exclusive_group()
        target.add_argument("--port-env", help="variable for the port (default API_PORT)")
        target.add_argument("--url-env", help="variable for the HTTP base URL instead of a port")
        parser.add_argument(
            "--budget", type=SelectCommand.budget, default="cover", help="cover or a percentage to keep"
        )
        parser.add_argument("--runner", choices=RUNNERS, help="choose a wrapper or override runner detection")
        parser.add_argument("--classpath", help="runner jars for javac, by default from Maven or Gradle")
        parser.add_argument("--repair", nargs="?", const="", help="check the pick with the runner or a repair command")
        parser.add_argument("--scope", help="regular expression that names the server a test uses during repair")
        parser.add_argument("--before", help="shell command to reset the API before each run")
        ReduceCommand.add_pick_options(parser)
        for option in self._later:
            parser.add_argument(option, nargs="*", help=argparse.SUPPRESS)
        parser.add_argument("suite", nargs=argparse.REMAINDER, help="-- python -m pytest tests")

    def run(self, args: argparse.Namespace) -> None:
        """Run the suite once and check the pick on request.

        Raises:
            ValueError: If in process recording is combined with proxy options or an option belongs to reduce.
            SystemExit: On interruption, a failed command or an unusable recording.
        """
        for option in self._later:
            if getattr(args, option[2:]) is not None:
                recording = shlex.quote(str(args.out / "suite.jsonl"))
                raise ValueError(
                    f"{self.name} has no {option}. Use --budget for one pick, or run {self.name} without it and then "
                    f"lesstests reduce --recording {recording} --out pick {option} ..."
                )
        from lesstests.repair.suite_repair import Scope
        from lesstests.suite.auto import AutoRun
        from lesstests.suite.runners import WRAPPERS, suite_for

        if (args.suite and args.suite[0] != "--") or (len(args.suite) < 2 and args.runner not in WRAPPERS):
            raise SystemExit("Give the suite command after --, for example -- python -m pytest tests")
        try:
            wrapper = WRAPPERS.get(args.runner)
            if wrapper:
                if wrapper.control != bool(args.upstream):
                    mode = "with" if wrapper.control else "without"
                    raise ValueError(f"Use --runner {args.runner} {mode} --upstream.")
            elif not args.in_process and not args.upstream:
                raise ValueError("Choose --in-process or --upstream.")
            if not args.upstream and any(x is not None for x in (args.listen, args.url_env, args.port_env)):
                raise ValueError("Use --in-process without --listen, --port-env or --url-env.")
            suite = suite_for(args.suite[1:], args.runner, args.classpath)
            if args.scope is not None and args.repair is None:
                raise ValueError("Use --scope with --repair.")
            run = AutoRun(
                args.listen or WatchCommand.address("0"),
                args.upstream,
                args.out,
                args.url_env or (args.port_env if args.port_env is not None else "API_PORT"),
                args.url_env is not None,
                args.report,
                args.openapi,
                args.base_path,
                Scope(re.compile(args.scope) if args.scope is not None else None),
            )
            code = run.run(suite, args.budget, args.repair, args.before)
        except re.error as error:
            raise SystemExit(f"Invalid --scope pattern: {error}") from error
        except KeyboardInterrupt:
            print("Interrupted. Run auto again with a fresh --out folder.", file=sys.stderr)
            raise SystemExit(130) from None
        except RuntimeError as error:
            raise SystemExit(str(error)) from error
        if code:
            raise SystemExit(code)


class HarCommand:
    """Import an HTTP archive that groups requests by API test."""

    name = "har"
    help = "record each page of a HAR file as one API test"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the capture and output folder."""
        parser.add_argument("--har", type=Path, required=True, help="HTTP archive with one page per test")
        parser.add_argument("--out", type=Path, required=True, help="folder for suite.jsonl")

    def run(self, args: argparse.Namespace) -> None:
        """Write the recording and report missing data.

        Raises:
            SystemExit: If the capture is invalid or a file cannot be read or written.
        """
        from lesstests.suite.har import HarImport

        capture = HarImport()
        try:
            recording = capture.read(args.har)
            recording.save(args.out / "suite.jsonl")
        except (OSError, ValueError) as error:
            raise SystemExit(f"har: {error}") from error
        print(
            f"{len(recording.tests)} pages, {len(recording.calls) - capture.unanswered} answered requests, "
            f"{capture.unanswered} unanswered, {capture.missing} known missing bodies. HAR has no test assertions."
        )


class JoinCommand:
    """Join the traffic of a suite run with the times of its tests."""

    name = "join"
    help = "give every recorded request its test and write the suite recording that `reduce` reads"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the run folder."""
        parser.add_argument("--run", type=Path, required=True, help="a run folder written by `watch` and the suite")

    @staticmethod
    def _listener_files(jar: Path) -> list[str]:
        """Name the classes in the listener jar of a run.

        Returns:
            The file names, or nothing for a jar that cannot be read.
        """
        from zipfile import ZipFile, is_zipfile

        if not is_zipfile(jar):
            return []
        with ZipFile(jar) as archive:
            return archive.namelist()

    @classmethod
    def _advice(cls, jar: Path) -> str:
        """Say why a JVM recording can hold tests without any request.

        Returns:
            The advice for the runner of this listener.
        """
        if "lesstests/ScalaCalls.class" not in cls._listener_files(jar):
            return (
                "With a proxy, point the test client at --listen and set --upstream to the server port. "
                "See docs/jvm.md#java-test-server-ports."
            )
        return (
            "ScalaTest with --in-process sees only route tests of Akka HTTP and Pekko HTTP. "
            "Calls that go directly to an http4s route or a Play controller are not recorded. "
            "Let such tests call a server, with --listen and --upstream and a client on the --listen port. "
            "See docs/jvm.md#scalatest-with-sbt."
        )

    def run(self, args: argparse.Namespace) -> None:
        """Write `suite.jsonl` and print what it holds.

        Raises:
            SystemExit: If the suite left no marks file or a required field is invalid.
            ValueError: If the marks or exchanges contain invalid JSON.
        """
        from lesstests.previous import PreviousResults
        from lesstests.suite.jvm import Listener
        from lesstests.suite.jvm_files import JvmFiles
        from lesstests.suite.watch import EXCHANGES, LAYOUT, MARKS, SuiteJoin

        if (args.run / MARKS).exists() or (args.run / EXCHANGES).exists():
            PreviousResults(args.run).keep(args.run / LAYOUT)
        jvm = (args.run / "lesstests.jar").is_file()
        status = args.run / "build.status"
        if not (args.run / MARKS).exists():
            if jvm and status.is_file():
                code = status.read_bytes().strip()
                if code.isdigit() and len(code) <= 3:
                    if int(code):
                        raise SystemExit(
                            f"No marks. The build exited with {int(code)}. Check the build log and record again."
                        )
                    message = (
                        "No marks. The build passed, but the listener saw no test. Check that the command ran tests."
                    )
                    if "lesstests/JUnitMarks.class" in self._listener_files(args.run / "lesstests.jar"):
                        message += f" {Listener.VINTAGE}"
                    raise SystemExit(message)
            raise SystemExit(f"{args.run / MARKS} is missing. Run the suite with the marks plugin, see `watch`.")
        if jvm:
            if not status.exists():
                print(
                    "Warning: A build stopped between JVM test plans can leave a partial recording. "
                    "Check that the build finished. Next time include the build.status part printed by watch.",
                    file=sys.stderr,
                )
            elif status.read_bytes().strip() not in (b"0", b"1"):
                raise SystemExit("The build stopped or build.status is invalid. Record the full suite again.")
            elif warning := JvmFiles.stopped_early(Path.cwd(), int(status.read_bytes())):
                print(warning, file=sys.stderr)
        try:
            join = SuiteJoin.read(args.run / MARKS)
            recording, owned = join.write(args.run)
        except json.JSONDecodeError as error:
            raise ValueError(
                "Invalid JSON in marks.jsonl or exchanges.jsonl. Check free space and use one writer per file. "
                "Record again in a fresh folder."
            ) from error
        except (KeyError, TypeError) as error:
            raise SystemExit(
                f"Check marks.jsonl and exchanges.jsonl in {args.run}. A required field is invalid."
            ) from error
        if join.ambiguous:
            print(
                f"Warning: Older marks cannot distinguish retries from data rows for {join.ambiguous} tests. "
                "Keeping all their requests. Record again with the new JVM listener to separate them.",
                file=sys.stderr,
            )
        for engine in sorted(join.unnamed):
            print(
                f"Warning: Some requests came from {engine} tests. They have no Class#method name, so a pick "
                "cannot keep them and a picked run leaves them out. Keep running these tests in full.",
                file=sys.stderr,
            )
        if join.incomplete:
            print(f"Warning: {join.incomplete} requests have incomplete bodies. See exchanges.jsonl.", file=sys.stderr)
        if (
            recording.tests
            and not (owned or recording.unowned or join.unanswered)
            and (args.run / "lesstests.jar").is_file()
        ):
            print("No HTTP requests recorded.", self._advice(args.run / "lesstests.jar"), file=sys.stderr)
        if not owned and recording.unowned and (args.run / "exchanges.jsonl.status").exists():
            print("No request matched a test. Check that both logs came from the same run and clock.", file=sys.stderr)
        for notice in join.notices(recording):
            print(notice)
        if join.retried:
            print(f"Outside the final test windows: {join.retried} from earlier attempts of retried tests.")
        passed = sum(recording.passed(test) for test in recording.tests)
        quiet = sum(recording.passed(test) for test in recording.tests if test not in join.with_requests)
        notice = f" {quiet} passing test{'s' if quiet != 1 else ''} with no recorded request." if quiet else ""
        print(
            f"{len(recording.tests)} tests ({passed} passed), {owned} requests with a test, "
            f"{recording.unowned} outside every test, {join.unanswered} with no answer.{notice}"
        )


class PostmanCommand:
    """Record, check or export a Postman collection."""

    name = "postman"
    help = "record Postman items with Newman or export a picked collection"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the original collection, the selection and the Newman inputs."""
        parser.add_argument("--collection", type=Path, required=True, help="original Postman collection JSON")
        parser.add_argument("--kept", type=Path, help="list of items from reduce or repair")
        parser.add_argument("--environment", type=Path, help="Postman environment JSON")
        parser.add_argument("--globals", type=Path, help="Postman globals JSON")
        parser.add_argument("--data", type=Path, help="Newman iteration data in CSV or JSON")
        parser.add_argument("--iterations", type=int, help="number of Newman iterations")
        parser.add_argument("--checks", type=Path, help="checks.json of the full run for repair")
        output = parser.add_mutually_exclusive_group(required=True)
        output.add_argument("--out", type=Path, help="record a run in this folder")
        output.add_argument("--report", type=Path, help="run the pick and write JUnit XML for repair")
        output.add_argument("--export", type=Path, help="write the pick as a new collection without running it")

    def run(self, args: argparse.Namespace) -> None:
        """Run Newman or write the smaller collection.

        Raises:
            ValueError: If the output mode lacks an input or the iteration count is invalid.
            SystemExit: If any item failed.
        """
        from lesstests.suite.postman import PostmanCollection

        if args.report and not args.checks:
            raise ValueError("Give --checks from the full run with --report")
        if (args.report or args.export) and not args.kept:
            raise ValueError("Give --kept to check or export a pick")
        if args.iterations is not None and args.iterations < 1:
            raise ValueError("--iterations must be positive")
        collection = PostmanCollection(args.collection, args.kept)
        if args.export:
            collection.export(args.export)
            return
        run = collection.run(
            environment=args.environment,
            globals=args.globals,
            iterationData=args.data,
            iterationCount=args.iterations,
        )
        if args.report:
            run.report(args.report, args.checks)
        else:
            run.save(args.out)
        if run.omitted:
            items = ", ".join(f"{test} ({count})" for test, count in run.omitted.items())
            print(f"Left out {run.omitted.total()} request bodies from {items}.")
        recording = run.recording
        passed = sum(recording.passed(test) for test in recording.tests)
        print(f"{len(recording.tests)} items ({passed} passed), {len(recording.calls)} answered requests.")
        if "failed" in recording.outcomes.values():
            raise SystemExit(1)


class RecordingCommand:
    """A command that works on a finished recording and needs RESTCov."""

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording and RESTCov."""
        parser.add_argument("--recording", type=Path, required=True, help="a folder made by `lesstests record`")
        RestCovOption.add_argument(parser)
        JaCoCoOption.add_argument(parser)

    @staticmethod
    def coverage(recording: Recording, restcov: RestCov, values: bool = False) -> SuiteCoverage:
        """Reuse the saved coverage while it still belongs to the recording, or measure it again.

        A read never writes the parameter values. Only `coverage` saves them, in their own file.

        Returns:
            The coverage, with parameter values only when `values` is set and they could be counted.
        """
        from lesstests.coverage.comparison import CoverageComparison
        from lesstests.coverage.restcov import Criterion, SuiteCoverage
        from lesstests.coverage.values import ParameterValues
        from lesstests.previous import PreviousResults

        saved = recording.folder / "coverage" / "coverage.json"
        coverage = SuiteCoverage.load_if_current(saved, recording)
        if coverage is None:
            coverage = SuiteCoverage.measure(recording, restcov, saved.parent)
            coverage.save(saved)

            # The comparison describes the coverage that was just replaced.
            PreviousResults(saved.parent).keep(saved.with_name(CoverageComparison.FILE))

        # A file written by the first version of this criterion holds the values too. They are counted afresh.
        coverage = coverage.only(Criterion.restcov())
        counter = ParameterValues.for_recording(recording) if values else None
        if counter is None:
            return coverage
        count = counter.saved(recording)
        if count is None:
            print(f"Counting the parameter values of {len(coverage.per_test)} tests in memory. `coverage` saves them.")
            count = counter.count(recording.records_for_coverage())
        if note := count.note():
            print(note)
        return counter.extend(coverage, count)


class CoverageCommand(RecordingCommand):
    """Measures the coverage of every recorded test with RESTCov."""

    name = "coverage"
    help = "measure the coverage of every recorded test with RESTCov"

    def run(self, args: argparse.Namespace) -> None:
        """Measure and save the coverage."""
        from lesstests.coverage.comparison import CodeComparison, CoverageComparison
        from lesstests.coverage.restcov import SuiteCoverage
        from lesstests.coverage.values import ParameterValues
        from lesstests.previous import PreviousResults
        from lesstests.record.recording_storage import Recording

        recording = Recording(args.recording.resolve())
        restcov = RestCovOption.restcov(args, recording.meta())

        # An unfinished recording is refused before any earlier result moves.
        recording.require_finished()
        out = recording.folder / "coverage"
        results = ("coverage.json", ParameterValues.FILE, CoverageComparison.FILE)
        if any((out / name).is_file() for name in results):
            previous = PreviousResults(out)
            for name in (*results, "suite", "tests", CoverageComparison.FOLDER):
                previous.keep(out / name)
        coverage = SuiteCoverage.measure(recording, restcov, out)
        coverage.save(out / "coverage.json")
        counter = ParameterValues.for_recording(recording)
        if counter is None:
            print("No API description at the path the recording names, so parameter values are not counted")
        else:
            count = counter.count(recording.records_for_coverage())
            counter.save(recording, count)
            coverage = counter.extend(coverage, count)
            if note := count.note():
                print(note)
        comparison = CoverageComparison.measure(recording, restcov, coverage, counter, out)
        comparison.save(out)
        print(comparison.report())
        code = JaCoCoOption.recording_code(args, recording, check=False)
        if code is not None:
            comparison.code = CodeComparison(code.check_observed(), code.check())
            comparison.save(out)
            print(comparison.code.report())


class CoverCommand(RecordingCommand):
    """Options shared by the two commands that can select a minimum cover."""

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the minimum cover and its traffic constraints."""
        super().add_arguments(parser)
        parser.add_argument("--prerequisites", type=Path, help="JSON file of required tests and isolated failures")
        parser.add_argument("--objective", choices=["tests"], help="keep the fewest tests, then the fewest requests")
        parser.add_argument("--traffic", help="comma separated families: commands,modes,fields,readbacks,disagreements")
        parser.add_argument("--traffic-share", type=float, help="minimum share of enabled traffic items, default 1")

    @staticmethod
    def prerequisites(args: argparse.Namespace, recording: Recording) -> Prerequisites | None:
        """Read the optional list of prerequisites.

        Returns:
            The checked requirements, or None for the ordinary study.

        Raises:
            SystemExit: If the list cannot be read or is invalid.
        """
        from lesstests.select.prerequisites import Prerequisites

        try:
            return Prerequisites.read(args.prerequisites, recording) if args.prerequisites else None
        except (OSError, ValueError) as error:
            raise SystemExit(f"--prerequisites: {error}") from error

    @staticmethod
    def options(args: argparse.Namespace) -> CoverOptions | None:
        """Read the settings only when minimum cover selection was requested.

        Returns:
            The cover settings or None for the original command.

        Raises:
            SystemExit: If a family or share is invalid.
        """
        from lesstests.select.selection import CoverOptions

        if args.objective is None and args.traffic is None and args.traffic_share is None:
            return None
        names = (
            tuple(dict.fromkeys(name.strip() for name in args.traffic.split(","))) if args.traffic is not None else ()
        )
        try:
            return CoverOptions(names, 1 if args.traffic_share is None else args.traffic_share)
        except ValueError as error:
            raise SystemExit(str(error)) from error


class SelectCommand(CoverCommand):
    """Builds the Selected and Random versions of the suite at each budget and reports the coverage they lose."""

    name = "select"
    help = "compare Selected with Random at each budget, from the recording alone"

    @staticmethod
    def budget(value: str) -> Budget | CoverBudget:
        """Read a percentage or the smallest cover budget.

        Returns:
            The requested budget.
        """
        from lesstests.select.selection import Budget, CoverBudget

        if value == "cover":
            return CoverBudget()
        percent = float(value.removesuffix("%"))
        budget = Budget(percent / 100)
        if percent < 1:
            larger = format(Decimal(str(percent)).scaleb(2), "f")
            print(f"{percent} means {percent} percent. For {larger} percent use {larger}.", file=sys.stderr)
        return budget

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, RESTCov, the budgets and the draws."""
        from lesstests.select.baselines import DEFAULT_BASELINES, BaselineCatalog
        from lesstests.select.filling import FILLING_RULES, FewestRequests

        super().add_arguments(parser)
        parser.add_argument("--budgets", nargs="+", type=self.budget, help="percentages to keep or cover")
        parser.add_argument("--filling-rule", choices=FILLING_RULES, default=FewestRequests.name)
        parser.add_argument(
            "--baselines",
            nargs="+",
            choices=BaselineCatalog.NAMES,
            help="the suites to compare Selected with, by default " + " and ".join(b.name for b in DEFAULT_BASELINES),
        )
        parser.add_argument("--draws", type=int, help="draws per budget of each baseline with a seed")
        parser.add_argument("--seed", type=int)
        parser.add_argument("--passing-only", action="store_true", help="only pick tests that passed alone")
        parser.add_argument(
            "--parameter-values",
            action="store_true",
            help="also keep every enum and boolean value the suite sends, the eighth criterion",
        )

    def run(self, args: argparse.Namespace) -> None:
        """Run the study and print the report.

        Raises:
            SystemExit: If the settings conflict or requested parameter values cannot be read.
        """
        from lesstests.coverage.traffic import TrafficCoverage
        from lesstests.record.recording_storage import Recording
        from lesstests.select.baselines import DEFAULT_BASELINES, BaselineCatalog
        from lesstests.select.filling import FILLING_RULES
        from lesstests.select.selection import Budget
        from lesstests.select.selection_comparison import CoverStudy, SelectionStudy

        options = self.options(args)

        # Families next to budgets join the budget study. An objective or a share asks for the minimum cover.
        budgeted = args.budgets is not None and args.objective is None and args.traffic_share is None
        if (
            options
            and not budgeted
            and any(value is not None for value in (args.budgets, args.draws, args.seed, args.baselines))
        ):
            raise SystemExit(
                "Budgets, baselines, draws and seed apply only to the fixed budget study. "
                "It takes --traffic, but not --objective or --traffic-share"
            )
        if options and not budgeted and args.parameter_values:
            raise SystemExit("Parameter values apply only to the fixed budget study")
        recording = Recording(args.recording.resolve())
        needs = self.prerequisites(args, recording)
        if needs and (args.baselines or args.draws or args.seed is not None or args.filling_rule != "fewest-requests"):
            raise SystemExit("--prerequisites supports Selected only, with no draws, baselines, seed or custom filling")
        restcov = RestCovOption.restcov(args, recording.meta())
        coverage = self.coverage(recording, restcov, values=options is None or budgeted)
        if args.parameter_values and not coverage.has_values:
            raise SystemExit("Parameter values need the API description the recording names, and it is missing")
        out = recording.folder / "selection"
        code = JaCoCoOption.recording_code(args, recording)
        if options is not None and not budgeted:
            CoverStudy(recording, coverage, restcov, code).run(out, options, args.passing_only, needs)
        else:
            rule = FILLING_RULES[args.filling_rule]
            traffic = TrafficCoverage.of(recording, coverage.full, options.families) if options else None
            try:
                study = SelectionStudy(
                    recording,
                    coverage,
                    restcov,
                    args.budgets or [Budget(0.75), Budget(0.5), Budget(0.25)],
                    0 if needs else (30 if args.draws is None else args.draws),
                    1 if args.seed is None else args.seed,
                    args.passing_only,
                    code,
                    baselines=BaselineCatalog.build(args.baselines, recording) if args.baselines else DEFAULT_BASELINES,
                    filling_rule=rule,
                    parameter_values=args.parameter_values,
                    traffic=traffic,
                    prerequisites=needs,
                )
            except ValueError as error:
                raise SystemExit(str(error)) from error
            study.run(out)
        print((out / "report.md").read_text(encoding="utf-8"))


class GapsCommand:
    """Compare a whole suite with an API description."""

    name = "gaps"
    help = "show documented items the suite missed and calls outside the description"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, description and private output file."""
        parser.add_argument("--recording", type=Path, required=True, help="a suite recording from join")
        parser.add_argument("--openapi", required=True, help="OpenAPI 3 or Swagger 2 file or loopback URL")
        parser.add_argument("--base-path", help="replace the server path in --openapi")
        parser.add_argument("--out", type=Path, help="new JSON file, by default gaps.json beside the recording")
        parser.add_argument("--show", action="store_true", help="print up to 40 missed items from the description")

    def run(self, args: argparse.Namespace) -> None:
        """Report gaps across all passing tests.

        Raises:
            ValueError: If the recording is malformed.
        """
        from lesstests.suite.gaps import GapReport
        from lesstests.suite.layout import SuiteRecording
        from lesstests.suite.openapi import OpenApiRoutes

        try:
            recording = SuiteRecording.load(args.recording)
        except (KeyError, TypeError) as error:
            raise ValueError("Expected suite.jsonl from `lesstests join`. Check --recording.") from error
        path = OpenApiRoutes.source(args.openapi, args.recording)
        if not path.exists():
            raise ValueError(
                f"No API description at {path}. Give --openapi an OpenAPI file from the project, "
                "or http://127.0.0.1:PORT/openapi.json of the running API."
            )
        routes = OpenApiRoutes.load(path, recording.calls, args.base_path, with_sources=True)
        GapReport(recording, routes).write(args.out or args.recording.with_name("gaps.json"), show=args.show)


class ReduceCommand:
    """Pick a smaller suite from a recording of any framework."""

    name = "reduce"
    help = "pick the tests to keep from a suite recording of any framework"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording file, the output folder and the budgets."""
        self.add_pick_options(parser)
        parser.add_argument("--looks", type=Path, help="keep every check found in looks.json for this recording")
        parser.add_argument("--solver-seconds", type=float, help="time limit per solver call, unlimited by default")
        parser.add_argument("--recording", type=Path, action="append", required=True, help="repeat for suite parts")
        parser.add_argument("--same-api", action="store_true", help="confirm that unnamed parts test one API")
        parser.add_argument("--out", type=Path, required=True, help="the folder for the pick lists")
        parser.add_argument("--keep", type=Path, help="test ids to include in every pick, one per line")
        parser.add_argument(
            "--budgets", nargs="+", type=SelectCommand.budget, help="cover (the default) or percentages to keep"
        )

    @staticmethod
    def _keep(path: Path, out: Path) -> frozenset[str]:
        """Read the list and guard it against being replaced by the reduction.

        Returns:
            The distinct ids.

        Raises:
            ValueError: If the list is empty or aliases an output file.
        """
        tests = frozenset(RepairCommand.ids(path))
        if not tests:
            raise ValueError(f"--keep file {path} has no test ids.")
        if out.is_dir():
            for file in out.iterdir():
                output = file.name in {"reduction.json", "reduction.md", "report.md", "report.html", "limits.json"}
                pick = re.fullmatch(r"(?:order|cover|[0-9]+(?:\.[0-9]+)?(?:e[+-][0-9]+)?)\.txt", file.name)
                if (output or pick) and file.is_file() and file.samefile(path):
                    raise ValueError(f"--keep file {path} is also a reduction output. Use another folder.")
        return tests

    @staticmethod
    def add_pick_options(parser: argparse.ArgumentParser) -> None:
        """Offer documented routes and a detailed report for the pick lists."""
        parser.add_argument("--openapi", help="file or loopback URL, also upstream path or app with auto")
        parser.add_argument("--base-path", help="replace the server path in --openapi, such as /api/v2")
        parser.add_argument(
            "--report", action="store_true", help="explain picks and budget losses in Markdown and HTML"
        )

    def run(self, args: argparse.Namespace) -> None:
        """Write one list of test ids per budget and print the summary.

        Raises:
            SystemExit: For missing fields, an empty pool or a solver without a usable result.
            ValueError: If a base path has no description or a budget cannot hold the required tests.
        """
        from contextlib import ExitStack

        from lesstests.select.selection import CoverBudget
        from lesstests.suite.layout import SuiteFile, SuiteParts, SuiteRecording, SuiteSource
        from lesstests.suite.openapi import OpenApiRoutes
        from lesstests.suite.pick import ReductionReport, SuitePicker

        required_tests = self._keep(args.keep, args.out) if args.keep else frozenset()
        if args.base_path is not None and not args.openapi:
            raise ValueError("--base-path needs --openapi")

        paths = args.recording
        args.recording = paths[0] if len(paths) == 1 else None
        if args.recording is not None and args.same_api:
            raise ValueError("--same-api needs multiple recordings")

        def pick(recording: SuiteRecording, source: SuiteSource | None = None) -> SuitePicker:
            calls = source if source is not None else recording.calls
            checks = None
            if args.looks:
                from lesstests.suite.checks import CheckedAnswers

                if isinstance(source, SuiteParts):
                    raise ValueError("--looks needs one recording")
                checks = CheckedAnswers.read(args.looks, args.recording, recording, source)
            spec = OpenApiRoutes.source(args.openapi, paths[0]) if args.openapi is not None else None
            routes = OpenApiRoutes.load(spec, calls, args.base_path) if spec else None
            return SuitePicker(
                recording,
                source,
                checks=checks,
                openapi=routes,
                required_tests=required_tests,
                solver_seconds=args.solver_seconds,
            )

        try:
            if args.recording is None:
                if args.out.exists() and any(args.out.iterdir()):
                    raise ValueError("Use an empty output folder for multiple recordings.")
                with ExitStack() as stack:
                    parts = [SuiteFile(stack.enter_context(path.open(encoding="utf-8"))) for path in paths]
                    combined = SuiteParts(parts, args.same_api)
                    picker = pick(combined.head, combined)
            elif args.recording.is_file():
                with args.recording.open(encoding="utf-8", newline="") as file:
                    source = SuiteFile(file, remember=True)
                    picker = pick(source.head, source)
            else:
                picker = pick(SuiteRecording.load(args.recording))
        except (KeyError, TypeError) as error:
            raise SystemExit("Expected suite.jsonl from `lesstests join`. Check --recording.") from error
        missing = (
            picker.recording.unanswered - picker.traffic.unanswered - sum(picker.recording.incomplete_requests.values())
        )
        if missing > 0:
            noun = "request belongs" if missing == 1 else "requests belong"
            print(
                f"{missing} unanswered {noun} to no passing test. "
                "Join the run again if an older version wrote this recording.",
                file=sys.stderr,
            )
        if picker.no_requests:
            print(picker.no_request_examples, file=sys.stdout if picker.tests else sys.stderr)
        if not picker.tests:
            print("No passing test has a request. Check the proxy address and the test marks.", file=sys.stderr)
            if args.out.is_dir():
                from lesstests.previous import exclusive_output

                with exclusive_output(args.out):
                    picker.retire(args.out)
            raise SystemExit(1)
        try:
            summary = picker.reduce(
                args.budgets or [CoverBudget()], args.out, report=args.report, layout=args.recording
            )
        except RuntimeError as error:
            raise SystemExit(f"reduce: {error}") from error
        print(ReductionReport(summary).markdown())
        if args.report:
            print("See report.html or report.md in the output folder. Run lesstests repair to check the pick.")
        if missing := summary.get("missing_picks"):
            raise ValueError(" ".join(missing.values()))


class WhyCommand:
    """Explain one test against the saved pick without running the solver."""

    name = "why"
    help = "show which kept tests cover the items of one recorded test"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the test, pick and recording options."""
        parser.add_argument("test", help="test id or a unique part of it")
        parser.add_argument("--recording", type=Path, required=True, help="suite.jsonl used for reduce")
        parser.add_argument("--pick", type=Path, required=True, help="pick folder or a list like pick/50.txt")
        parser.add_argument("--looks", type=Path, help="same looks.json as for reduce")
        parser.add_argument("--openapi", help="same description file or loopback URL as for reduce")
        parser.add_argument("--base-path", help="same base path as for reduce")

    def run(self, args: argparse.Namespace) -> None:
        """Show the calls and item owners from this pick.

        Raises:
            ValueError: If the pick, recording or item options disagree.
        """
        from lesstests.suite.checks import CheckedAnswers
        from lesstests.suite.layout import SuiteFile
        from lesstests.suite.openapi import OpenApiRoutes
        from lesstests.suite.pick import SuitePicker
        from lesstests.suite.report import PickExplanation

        path = args.pick / "cover.txt" if args.pick.is_dir() else args.pick
        if args.pick.is_dir() and not path.is_file():
            lists = list(args.pick.glob("[0-9]*.txt"))
            if len(lists) == 1:
                path = lists[0]
        if not path.is_file():
            raise ValueError("No pick list found. Give the path to a saved list, such as --pick pick/50.txt.")
        kept = RepairCommand.ids(path)
        summary = json.loads((path.parent / "reduction.json").read_text(encoding="utf-8"))
        try:
            label = "cover" if path.name == "cover.txt" else path.stem + "%"
            saved = summary["picks"][label]
            if ("observed_checks" in summary) != bool(args.looks):
                raise ValueError("Use the same --looks option as for reduce.")
            if ("routes" in summary) != bool(args.openapi) or (args.base_path is not None and not args.openapi):
                raise ValueError("Use the same --openapi and --base-path options as for reduce.")
            with args.recording.open(encoding="utf-8", newline="") as file:
                source = SuiteFile(file, remember=True)
                head = source.head
                checks = CheckedAnswers.read(args.looks, args.recording, head, source) if args.looks else None
                spec = OpenApiRoutes.source(args.openapi, args.recording) if args.openapi is not None else None
                routes = OpenApiRoutes.load(spec, source, args.base_path) if spec else None
                picker = SuitePicker(head, source, checks=checks, openapi=routes)
                if "recording_sha256" not in summary:
                    print("Warning: No hash in this pick. I could not check the exact recording.", file=sys.stderr)
                elif summary["recording_sha256"] != head.source_sha256:
                    raise ValueError("Use the exact recording that produced this pick. Check --recording.")
                if (
                    head.tests != RepairCommand.ids(path.parent / "order.txt")
                    or len(kept) != len(set(kept))
                    or not set(kept) <= picker.per_test.keys()
                    or len(kept) != saved["tests"]
                    or sum(picker.requests[t] for t in kept) != saved["requests"]
                    or picker.families(kept) != saved["items"]
                    or picker.families(picker.tests) != summary["items"]
                    or (routes and routes.summary() != summary["routes"])
                ):
                    raise ValueError("The pick does not match the recording or options. Check the inputs to reduce.")
                PickExplanation(picker, kept).show(args.test, source)
        except (KeyError, TypeError) as error:
            raise ValueError("Expected suite.jsonl and a pick from reduce.") from error


class DailyCommand:
    """Save exclusions for future suite runs."""

    name = "daily"
    help = "save covered tests to leave out or check a saved plan without running tests"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the export and offline check options."""
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--run", type=Path, help="recording folder made with LESSTESTS_SOURCES=1")
        mode.add_argument("--check", type=Path, help="check the saved plan against local files")
        parser.add_argument("--current", type=Path, help="optional list of current test ids for --check")
        parser.add_argument("--pick", type=Path, help="folder from reduce for a separately repaired list")
        parser.add_argument("--kept", type=Path, help="cover.txt or repaired.txt from this run")
        parser.add_argument("--out", type=Path, help="new JSON file for the daily run")
        parser.add_argument("--rotate", type=int, metavar="N", help="run each left out test on one of every N workdays")

    def run(self, args: argparse.Namespace) -> None:
        """Export the exclusions or check whether enough remain useful.

        Raises:
            SystemExit: When a new recording is recommended.
            ValueError: For incompatible options.
        """
        if args.check:
            from lesstests.suite.daily_plan import DailyPlan

            if args.kept or args.out or args.pick or args.rotate is not None:
                raise ValueError("--check does not take --kept, --pick, --out or --rotate.")
            current = set(RepairCommand.ids(args.current)) if args.current else None
            if DailyPlan(args.check).stale(current):
                raise SystemExit(1)
            return
        if not args.kept or not args.out or args.current:
            raise ValueError("--run needs --kept and --out. Only --check takes --current.")
        if args.rotate is not None and args.rotate < 2:
            raise ValueError("--rotate needs at least 2 workdays. With 1 every test runs each time.")
        from lesstests.suite.daily import DailyPick
        from lesstests.suite.daily_plan import DailyPlan

        pick = args.pick or args.kept.parent
        if not args.pick and args.kept.resolve() == (args.run / "checked/repaired.txt").resolve():
            pick = args.run / "pick"
        plan = DailyPick(args.run, RepairCommand.ids(args.kept), pick)
        plan.save(args.out, args.rotate)
        if always := DailyPlan.always(plan.sources):
            print(always)
        if not plan.dropped:
            print("This plan leaves out no tests. Run the full suite until it changes.")
            return
        if often := DailyPlan.often(plan.opened, Path.cwd()):
            print(often)
        print(f"Up to {len(plan.dropped)} of {len(plan.sources)} tests can be left out. Review ids before committing.")
        if args.rotate:
            print(f"Each of them still runs on one of every {args.rotate} workdays.")


class DailyJvmCommand:
    """Run a daily plan through a Java build."""

    name = "daily-jvm"
    help = "run a daily plan with a JUnit or TestNG listener"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the plan, framework and build command."""
        parser.add_argument("--plan", type=Path, required=True, help="the file saved by daily")
        parser.add_argument("--runner", choices=["junit", "testng"], required=True)
        parser.add_argument("--classpath", help="runner jars for javac instead of the local cache")
        parser.add_argument("suite", nargs=argparse.REMAINDER, help="-- mvn test or -- ./gradlew test")

    def run(self, args: argparse.Namespace) -> None:
        """Run the build and check every omission.

        Raises:
            SystemExit: With the daily run status or for a missing build command.
        """
        from lesstests.suite.daily_jvm import DailyJvm

        if len(args.suite) < 3 or args.suite[0] != "--":
            raise SystemExit("Give a test command after --, for example -- mvn test")
        try:
            raise SystemExit(DailyJvm(args.plan, args.runner).run(args.suite[1:], args.classpath))
        except KeyboardInterrupt:
            raise SystemExit(130) from None


class CodeCeilingCommand:
    """Compare a saved selection study with a white box yardstick."""

    name = "code-ceiling"
    help = "measure the best server line coverage at each size in a saved selection study"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, solver limit and target shares."""
        parser.add_argument("--recording", required=True, type=Path)
        parser.add_argument("--out", type=Path, help="output folder, defaults to the code-ceiling folder")
        parser.add_argument("--plan", type=Path, help="also compare the Select suite in this plan.json")
        parser.add_argument("--seconds", type=float, default=60, help="time limit for each program")
        parser.add_argument("--shares", type=float, nargs="+", default=[1.0], help="line shares for minimum covers")
        JaCoCoOption.add_argument(parser)

    def run(self, args: argparse.Namespace) -> None:
        """Add the yardstick to the study report and save each suite and its solver bound.

        Raises:
            ValueError: If the recording has no server coverage.
        """
        from lesstests.bench.versions import VersionPlan
        from lesstests.record.recording_storage import Recording
        from lesstests.select.code_ceiling import CeilingStudy
        from lesstests.select.selection_comparison import StudyReport
        from lesstests.subject.java import Outcome

        recording = Recording(args.recording.resolve())

        # Checking can write check.json into the source recording.
        code = JaCoCoOption.recording_code(args, recording, check=False)
        if code is None:
            raise ValueError("The code ceiling needs a recording with server code coverage")
        folder = recording.folder / "selection"
        result = json.loads((folder / "selection.json").read_text(encoding="utf-8"))
        records = recording.records_for_coverage()
        pool = [r.test for r in records if not result["passing_only"] or r.outcome is Outcome.PASSED]
        study = CeilingStudy(code.lines([r.test for r in records]), pool, args.seconds)
        study.measure(result, args.shares, VersionPlan.load(args.plan) if args.plan else None)
        out = args.out or recording.folder / "code-ceiling"
        out.mkdir(parents=True, exist_ok=True)
        report = StudyReport(result)
        write_private(out / "selection.json", json.dumps(result, indent=1))
        write_private(out / "report.md", report.markdown())
        write_private(out / "code-lost.md", report.code_lost())
        print(report.markdown())


class MergeCommand(RecordingCommand):
    """Merges tests that hit the same operation and status, then plans the Select and Select + Merge versions."""

    name = "merge"
    help = "merge tests with the same operation and status, check each merge live, and plan the versions"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, RESTCov, the output folder and the credentials."""
        super().add_arguments(parser)
        parser.add_argument("--out", type=Path, required=True, help="the merge folder")
        parser.add_argument("--rounds", type=int, default=4, help="how often a failed merge may be split")
        EnvFile.add_argument(parser)

    def run(self, args: argparse.Namespace) -> None:
        """Run the Merge step and print the plan."""
        from lesstests.merge.merge_and_plan import MergeStudy
        from lesstests.record.recording_storage import Recording

        recording = Recording(args.recording.resolve())
        restcov = RestCovOption.restcov(args, recording.meta())
        coverage = self.coverage(recording, restcov)
        env, code = EnvFile.read(args.env_file), JaCoCoOption.recording_code(args, recording)
        study = MergeStudy(recording, restcov, coverage, env, args.rounds, Progress.recorded, code)
        print(study.run(args.out.resolve()).markdown())


class PlanCommand(CoverCommand):
    """Plans Original and Select without the Merge step, for a suite Merge can't rewrite."""

    name = "plan"
    help = "plan the Original and Select versions for the benchmark, without Merge"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, RESTCov and the output folder."""
        super().add_arguments(parser)
        parser.add_argument("--out", type=Path, required=True, help="the plan folder that `bench --plan` reads")

    def run(self, args: argparse.Namespace) -> None:
        """Pick Select's tests and write the folder the benchmark reads."""
        from lesstests.merge.merge_and_plan import PlanStudy
        from lesstests.record.recording_storage import Recording

        options = self.options(args)
        recording = Recording(args.recording.resolve())
        needs = self.prerequisites(args, recording)
        coverage = self.coverage(recording, RestCovOption.restcov(args, recording.meta()))
        code = JaCoCoOption.recording_code(args, recording)
        print(PlanStudy(recording, coverage, code).run(args.out.resolve(), options, needs))


class BenchCommand:
    """Runs Original, Select and Select + Merge as whole suites in rounds and reports runtime and kept coverage."""

    name = "bench"
    help = "run every planned version as a whole suite, in rounds, and report runtime and kept coverage"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the merge folder, the rounds, RESTCov and the credentials."""
        parser.add_argument(
            "--plan", "--merge", dest="plan", type=Path, required=True, help="a folder made by `merge` or `plan`"
        )
        parser.add_argument("--rounds", type=self.at_least_one, default=10)
        parser.add_argument("--warmup", type=int, default=1, help="Original runs before the counted rounds")
        parser.add_argument("--out", type=Path, help="the benchmark folder, by default `bench` in the merge folder")
        parser.add_argument(
            "--no-code-coverage",
            action="store_true",
            help="run without the JaCoCo agent even when the recording has code coverage, such as to time its cost",
        )
        RestCovOption.add_argument(parser)
        JaCoCoOption.add_argument(parser)
        EnvFile.add_argument(parser)

    @staticmethod
    def at_least_one(text: str) -> int:
        """Read a number of rounds, since a report needs at least one.

        Returns:
            The number.

        Raises:
            argparse.ArgumentTypeError: If it's below 1.
        """
        number = int(text)
        if number < 1:
            raise argparse.ArgumentTypeError("needs at least 1")
        return number

    def run(self, args: argparse.Namespace) -> None:
        """Run the benchmark and print the report."""
        from lesstests.api_traffic.api_specification import ApiDescription
        from lesstests.bench.benchmark import Benchmark, BenchReport
        from lesstests.bench.versions import VersionPlan
        from lesstests.coverage.code import BenchCode
        from lesstests.merge.merge_and_plan import MergeFolder
        from lesstests.record.recording_storage import Recording
        from lesstests.subject.subjects import Runners, SuiteCatalog

        folder = MergeFolder(args.plan.resolve())
        out = (args.out or folder.folder / "bench").resolve()
        meta = folder.meta()
        restcov = RestCovOption.restcov(args, meta)
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        subject = SuiteCatalog.recorded(meta)
        code = None
        if meta.get("code_coverage") and not args.no_code_coverage:
            code = JaCoCoOption.recording_code(args, Recording(Path(meta["recording"])))
        connection = subject.connect(EnvFile.read(args.env_file), code.jacoco if code else None)

        # Merge or Record already compiled this copy, and every version runs from it.
        project = subject.toolchain.project(Path(meta["project"]), folder.project, ())
        runner = Runners.of(subject, project, out, connection.settings)
        plan = folder.plan()
        service = connection.service
        benchmark = Benchmark(
            plan, runner, connection.proxy, connection.proxy.log, service, (restcov, api), connection.code
        )
        runs = benchmark.run(out, args.rounds, args.warmup, Progress.benched)
        kept = None
        if code is not None:
            kept = BenchCode.count(code, Benchmark.dumps(out, runs), VersionPlan.ORIGINAL)
            write_private(out / "code-coverage.json", json.dumps(kept.to_dict(), indent=1))
        report = BenchReport(plan, runs, Benchmark.repeated(out, args.rounds), kept).markdown()
        write_private(out / "report.md", report)
        print(report)


class FaultsCommand:
    """List the response faults received by recorded tests."""

    name = "faults"
    help = "list response fault families and count their receivers"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, output file and optional kept test ids."""
        parser.add_argument("--recording", type=Path, required=True, help="folder containing the recorded tests")
        parser.add_argument("--out", type=Path, required=True, help="write the families to this JSON file")
        parser.add_argument("--kept", type=Path, help="text file with one kept test id per line")

    def run(self, args: argparse.Namespace) -> None:
        """Save the inventory and print its counts."""
        from lesstests.api_traffic.api_specification import ApiDescription
        from lesstests.faults.fault_discovery import FaultInventory
        from lesstests.record.recording_storage import Recording

        recording = Recording(args.recording)
        meta = recording.meta()
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        inventory = FaultInventory.build(recording, api)
        kept = (
            {line.strip() for line in args.kept.read_text(encoding="utf-8").splitlines() if line.strip()}
            if args.kept
            else None
        )
        report = inventory.report(kept)
        inventory.save(args.out)
        print(json.dumps(report, indent=2))


class FaultPlanCommand:
    """Draw response faults offline."""

    name = "fault-plan"
    help = "sample response faults and estimate their run time"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Choose the sampling frame and size."""
        parser.add_argument("--recording", type=Path, required=True, help="folder containing the recorded tests")
        parser.add_argument("--out", type=Path, required=True, help="write the sampled schedule to this JSON file")
        parser.add_argument("--size", type=BenchCommand.at_least_one, required=True, help="maximum families to sample")
        parser.add_argument("--seed", type=int, default=25, help="seed for family and receiver draws (default 25)")
        parser.add_argument(
            "--test-limit", type=BenchCommand.at_least_one, default=3, help="maximum tests per family (default 3)"
        )

    def run(self, args: argparse.Namespace) -> None:
        """Save the reproducible plan and print its costs."""
        from lesstests.faults.plan_fault_injection import FaultPlan
        from lesstests.record.recording_storage import Recording

        plan = FaultPlan.build(Recording(args.recording), args.size, args.seed, args.test_limit)
        plan.save(args.out)
        print(json.dumps(plan.report(), indent=2))


class FaultRunCommand:
    """Execute a saved plan with explicit permission."""

    name = "fault-run"
    help = "run isolated tests against the planned faults"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Choose the saved plan, results folder and early gate."""
        parser.add_argument("--plan", type=Path, required=True, help="saved fault plan JSON file")
        parser.add_argument(
            "--out", type=Path, required=True, help="results folder outside the recording, also used to resume"
        )
        parser.allow_abbrev = False
        parser.add_argument("--live", action="store_true", help="start the service and run the tests")
        parser.add_argument("--gate", action="store_true", help="check the verdict mix after 20 families")
        EnvFile.add_argument(parser)

    def run(self, args: argparse.Namespace) -> None:
        """Print the cost before connecting to the service.

        Raises:
            SystemExit: If the run lacks explicit consent or would write into the recording.
        """
        from lesstests.faults.plan_fault_injection import FaultPlan
        from lesstests.faults.run_fault_injection import FaultRun, FaultSession

        plan = FaultPlan.load(args.plan)
        print(f"Recording: {plan.recording}\n{json.dumps(plan.report(), indent=2)}", flush=True)
        if not args.live:
            raise SystemExit("Pass --live to start this fault run")
        folder = args.out.resolve()
        if folder.is_relative_to(Path(plan.recording)):
            raise SystemExit("Choose a results folder outside the recording")
        experiment = FaultRun(plan, folder)
        env = EnvFile.read(args.env_file)
        experiment.run(lambda: FaultSession.open(plan, folder, env), args.gate, experiment.identity(env))


class KnownBugsCommand:
    """Counts the hand labelled faults that the saved versions of a `select` run keep."""

    name = "known-bugs"
    help = "count the hand labelled faults each saved version of a select run keeps"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, the labels file, the saved run and the output folder."""
        parser.add_argument("--recording", type=Path, required=True, help="a recording with a saved `select` run")
        parser.add_argument("--labels", type=Path, required=True, help="the labels file of this suite")
        parser.add_argument("--selection", type=Path, help="a selection.json, by default the one in the recording")
        parser.add_argument("--out", type=Path, help="the output folder, by default `known-bugs` in the recording")

    def run(self, args: argparse.Namespace) -> None:
        """Score the saved versions and print the report.

        Raises:
            SystemExit: If the saved run is missing, or the labels file breaks a rule or does not fit the recording.
        """
        from lesstests.labels.known_bug_retention import KnownBugsStudy, SavedSelection
        from lesstests.labels.labels import LabelFile
        from lesstests.record.recording_storage import Recording

        recording = Recording(args.recording.resolve())
        saved = args.selection or recording.folder / "selection" / "selection.json"
        if not saved.exists():
            raise SystemExit(f"{saved} is missing. Run `lesstests select` on the recording first")
        out = (args.out or recording.folder / "known-bugs").resolve()
        try:
            KnownBugsStudy(recording, LabelFile.load(args.labels), SavedSelection.load(saved)).run(out)
        except (OSError, ValueError) as error:
            raise SystemExit(str(error)) from error
        print((out / "report.md").read_text(encoding="utf-8"))


class CasesCommand:
    """List the request cases of one recording that another recording never sends."""

    name = "cases"
    help = "list the request cases of the original recording that the new recording never sends"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the two recordings."""
        from lesstests.subject.subjects import SUBJECTS

        parser.add_argument("--original", type=Path, required=True, help="the recording whose cases must stay")
        parser.add_argument("--new", type=Path, required=True, help="the recording that should still send them")
        parser.add_argument(
            "--removal", action="store_true", help="compare with removal of whole tests at the new request count"
        )
        parser.add_argument("--draws", type=BenchCommand.at_least_one, default=30, help="random fills (default 30)")
        parser.add_argument("--seed", type=int, default=1, help="seed of the random fills (default 1)")
        parser.add_argument(
            "--subject", choices=sorted(SUBJECTS), help="whose origins to use, by default the recording's"
        )

    @staticmethod
    def subject(recording: Recording) -> str | None:
        """Read the subject of the original recording. Both recordings get its origins.

        Returns:
            The subject name, or None when the facts name none the tool knows, with a word on stderr.
        """
        from lesstests.subject.subjects import SUBJECTS

        try:
            name = recording.meta().get("subject") if recording.has_meta else None
        except (ValueError, OSError, AttributeError):
            name = "unreadable"
        if name is not None and (not isinstance(name, str) or name not in SUBJECTS):
            print(f"The recording names no known subject ({name!r}), so the default origins apply", file=sys.stderr)
            return None
        return name

    def run(self, args: argparse.Namespace) -> None:
        """Print one line per lost case and a count.

        Raises:
            SystemExit: With code 1 when a case is lost, or with a message when a path is no recording.
        """
        from lesstests.cases.origins import RunIds
        from lesstests.cases.run import LostCases, RecordingCases
        from lesstests.record.recording_storage import Recording
        from lesstests.subject.subjects import SUBJECTS, SuiteCatalog

        recordings = [Recording(path.resolve()) for path in (args.original, args.new)]
        for recording in recordings:
            if not recording.has_meta and not recording.tests_folder.is_dir():
                raise SystemExit(f"{recording.folder} is no recording: it has neither meta.json nor tests/")
        name = args.subject or self.subject(recordings[0])
        origins = SuiteCatalog.subject(name, None).case_origins if name in SUBJECTS else RunIds
        try:
            original, new = (RecordingCases.read(recording, origins) for recording in recordings)
        except ValueError as error:
            raise SystemExit(str(error)) from error
        for name, cases in (("original", original), ("new", new)):
            if cases.failed:
                print(f"The {name} recording has {len(cases.failed)} tests that did not pass", file=sys.stderr)
        report = LostCases(original, new)
        for line in report.lines():
            print(line)
        print(report.summary())
        if args.removal:
            self.removal(original, new, args.draws, args.seed)
        if report.lost:
            raise SystemExit(1)

    @staticmethod
    def removal(original: RecordingCases, new: RecordingCases, draws: int, seed: int) -> None:
        """Print what removal of whole original tests keeps at the new request count."""
        from lesstests.select.removal import CaseRemoval

        budget = sum(new.requests.values())
        removal = CaseRemoval(original.by_test, original.requests)
        best = removal.best(budget)
        fills = removal.random_fills(budget, draws, seed)
        kept = len(original.all & new.all)
        print(f"At {budget} requests the new recording keeps {kept} of {len(original.all)} original cases.")
        print(
            f"Most cases that whole original tests keep within {budget} requests: "
            f"{best.cases} cases with {len(best.tests)} tests and {best.requests} requests"
        )

        # A median of an even number of draws can end in a half, and `:g` would turn a big one into 1e+06.
        median = f"{fills.median:.1f}".removesuffix(".0")
        print(f"{draws} random fills within {budget} requests: median {median} cases, best {fills.best}")


class HooksCommand:
    """Say where the requests of a recording come from, without running anything."""

    name = "hooks"
    help = "split the requests of a recording by test body, hook around a test and shared fixture"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, its frame file, the edge margin and the JSON file."""
        parser.add_argument("--recording", type=Path, required=True, help="a recording whose exchanges have times")
        parser.add_argument("--frames", type=Path, help="the frame file (default frames.jsonl in the recording)")
        parser.add_argument("--margin-ms", type=self.margin, default=5.0, help="how close to a frame edge is near")
        parser.add_argument("--out", type=Path, help="also write the split to this JSON file")

    @staticmethod
    def margin(text: str) -> float:
        """Read a margin in milliseconds.

        Returns:
            The margin.

        Raises:
            ArgumentTypeError: If it is not between 0 and one hour, which also catches `nan` and `inf`.
        """
        value = float(text)
        if not 0 <= value <= 3_600_000:
            raise argparse.ArgumentTypeError(f"{text} is not a number of milliseconds from 0 to one hour")
        return value

    def run(self, args: argparse.Namespace) -> None:
        """Print the split and save it when asked.

        Raises:
            SystemExit: If an input is missing or broken, or the output can't be written.
        """
        from lesstests.record.recording_storage import Recording
        from lesstests.request_breakdown.classify_requests import RequestBreakdown
        from lesstests.request_breakdown.execution_intervals import ExecutionIntervalFile

        recording = Recording(args.recording)
        frames_path = args.frames or recording.folder / "frames.jsonl"
        if not recording.tests_folder.is_dir():
            raise SystemExit(f"{recording.folder} holds no recorded tests")
        if args.out:
            self.check_out(args.out, recording, frames_path)
        try:
            frames = ExecutionIntervalFile(frames_path).read()
            exchanges = [exchange for record in recording.records() for exchange in record.exchanges]
            split = RequestBreakdown.join(frames, exchanges, round(args.margin_ms * 1e6))
        except (OSError, ValueError) as error:
            raise SystemExit(str(error)) from error
        print(split.report())
        if args.out:
            try:
                write_private(args.out, json.dumps(split.to_dict(), indent=1) + "\n")
            except OSError as error:
                raise SystemExit(f"{args.out}: {error}") from error

    @staticmethod
    def check_out(out: Path, recording: Recording, frames: Path) -> None:
        """Refuse an output that is an input of the recording by path or by file identity, or would become a record.

        Raises:
            SystemExit: If the output is an input, a new record or a folder, or its folder can't be reached.
        """
        inputs = [frames, recording.folder / "meta.json", *recording.tests_folder.glob("*.json")]
        try:
            target = out.resolve()
            named = target in {path.resolve() for path in inputs}
            same = out.exists() and any(path.exists() and path.samefile(out) for path in inputs)
            record = target.parent == recording.tests_folder.resolve() and target.suffix == ".json"
            usable = target.parent.is_dir() and not target.is_dir()
        except (OSError, RuntimeError) as error:
            raise SystemExit(f"{out}: {error}") from error
        if named or same or record:
            raise SystemExit(f"{out} is an input of the recording")
        if not usable:
            raise SystemExit(f"{out} is a folder or its folder does not exist")


class AnswersCommand:
    """Compare stable answers in saved recordings."""

    name = "answers"
    help = "compare a run with stable answers from reference recordings"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recordings, match mode, report format and exit policy."""
        from lesstests.answers import MATCHING

        parser.add_argument("--reference", type=Path, action="extend", nargs="+", required=True)
        parser.add_argument("--run", type=Path, required=True)
        parser.add_argument("--fail-on-unjudged", action="store_true", help="exit 3 for unjudged exchanges alone")
        parser.add_argument("--match", choices=MATCHING, default="literal")
        parser.add_argument("--format", choices=("text", "json"), default="text")

    def run(self, args: argparse.Namespace) -> None:
        """Print the report.

        Raises:
            SystemExit: With code one for changes, two for bad input, three for gaps on request or four for a crash.
        """
        from lesstests.answers import AnswerInputError, AnswerReport

        try:
            report = AnswerReport.compare(args.reference, args.run, args.match)
            print(json.dumps(report.json()) if args.format == "json" else "\n".join(map(safe_message, report.lines())))
        except AnswerInputError as error:
            print(f"Cannot compare recordings: {safe_message(str(error))}", file=sys.stderr)
            raise SystemExit(2) from error
        except Exception as error:
            print(safe_message(traceback.format_exc()), file=sys.stderr, end="")
            raise SystemExit(4) from error
        if report.changes:
            raise SystemExit(1)
        if args.fail_on_unjudged and (report.unjudged_references or report.extra_run_exchanges):
            raise SystemExit(3)


class LooksCommand:
    """Find changes to API responses that make a test fail."""

    name = "looks"
    help = "run each test against changed answers and report which changes make it fail"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, runner, service and limits."""
        from lesstests.repair.runner import ID_STYLES

        parser.add_argument("--recording", type=Path, required=True, help="suite.jsonl written by join")
        parser.add_argument("--out", type=Path, required=True, help="new folder for results and runner logs")
        runner = parser.add_mutually_exclusive_group(required=True)
        runner.add_argument("--run", help="as in repair, run {tests} or {file} and write {report} or {reports}")
        runner.add_argument("--junit-classpath", help="run compiled JUnit Jupiter methods directly on this classpath")
        parser.add_argument("--cwd", type=Path, help="folder for the runner")
        parser.add_argument(
            "--ids", choices=sorted(ID_STYLES), help="default pytest for --run, junit for compiled tests"
        )
        parser.add_argument("--max-runs", type=BenchCommand.at_least_one, default=200, help="total run limit (200)")
        parser.add_argument("--timeout", type=float, help="seconds allowed per command")
        parser.add_argument("--upstream", type=WatchCommand.address, help="use a live test API instead of replay")
        parser.add_argument("--before", help="reset command before each run")
        target = parser.add_mutually_exclusive_group()
        target.add_argument("--port-env", default="API_PORT", help="variable for the port (default API_PORT)")
        target.add_argument("--url-env", help="variable for the HTTP base URL instead of a port")

    def run(self, args: argparse.Namespace) -> None:
        """Run the tests and report the changes that they notice.

        Raises:
            SystemExit: If a reset command failed or the recording is invalid.
            ValueError: If compiled tests are given pytest ids.
        """
        from contextlib import ExitStack
        from tempfile import TemporaryDirectory

        from lesstests.repair.runner import ID_STYLES, CommandRunner
        from lesstests.suite.jvm import JUnitProbe
        from lesstests.suite.looks import Looks
        from lesstests.suite.replay import Replay

        try:
            with ExitStack() as stack:
                command, ids = args.run, args.ids or "pytest"
                if args.junit_classpath is not None:
                    if args.ids == "pytest":
                        raise ValueError("--junit-classpath requires JUnit ids, not --ids pytest.")
                    folder = Path(stack.enter_context(TemporaryDirectory()))
                    command = JUnitProbe.command(args.junit_classpath, args.cwd, folder)
                    ids = "junit"
                runner = CommandRunner(
                    command, args.out / "runs", ID_STYLES[ids], args.before, args.cwd, args.timeout, args.max_runs
                )
                study = Looks(runner, Replay(args.upstream), args.url_env or args.port_env, args.url_env is not None)
                warning = study.run(args.recording, args.out)
        except RuntimeError as error:
            raise SystemExit(str(error)) from error
        except (KeyError, TypeError) as error:
            raise SystemExit("Expected suite.jsonl from lesstests join.") from error
        if warning:
            raise SystemExit(warning)


class RepairCommand:
    """Run a picked list alone and add back the dropped tests it needs."""

    name = "repair"
    help = "run a picked list alone with the suite's own runner and add back the tests it needs"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the lists, the run command and the limits."""
        from lesstests.repair.runner import ID_STYLES

        parser.add_argument("--order", type=Path, required=True, help="every test id of the suite, one per line")
        parser.add_argument("--kept", type=Path, required=True, help="the picked test ids, one per line")
        parser.add_argument("--out", type=Path, required=True, help="the folder for the repaired list and the runs")
        parser.add_argument(
            "--run",
            required=True,
            help="shell command that runs {tests} or the ids in {file} and writes {report} or {reports}",
        )
        parser.add_argument("--before", help="shell command that gives every run a fresh server")
        parser.add_argument("--cwd", type=Path, help="the folder both commands run in")
        parser.add_argument("--scope", help="regular expression that names the server a test uses")
        parser.add_argument("--ids", choices=sorted(ID_STYLES), default="pytest", help="how the report names a test")
        parser.add_argument("--repeats", type=BenchCommand.at_least_one, default=2, help="runs of each full list")
        parser.add_argument("--max-runs", type=BenchCommand.at_least_one, help="stop starting runs after this many")
        parser.add_argument("--timeout", type=float, help="seconds one run may take")

    @staticmethod
    def ids(path: Path) -> list[str]:
        """Read a list file.

        Returns:
            The exact ids, without blank lines.
        """
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    @staticmethod
    def retried(order: Path) -> list[str]:
        """Read which tests needed a retry in the full run.

        Returns:
            The list that `reduce` wrote next to the order, or an empty list without one.
        """
        summary = order.with_name("reduction.json")
        return json.loads(summary.read_text(encoding="utf-8")).get("retried", []) if summary.is_file() else []

    @staticmethod
    def recorded(order: Path) -> float | None:
        """Find how long the tests took in the recording of this pick, in the folder around it or in `run`.

        Returns:
            The seconds, or None without that recording.
        """
        from lesstests.suite.watch import LAYOUT, MARKS, SuiteJoin

        summary = order.with_name("reduction.json")
        if not summary.is_file():
            return None
        digest = json.loads(summary.read_text(encoding="utf-8")).get("recording_sha256")
        for folder in (order.parent.parent, order.parent.parent / "run"):
            layout = folder / LAYOUT
            if layout.is_file() and hashlib.sha256(layout.read_bytes()).hexdigest() == digest:
                return SuiteJoin.seconds(folder / MARKS)
        return None

    def run(self, args: argparse.Namespace) -> None:
        """Write the repaired list and print what was added back.

        Raises:
            SystemExit: If an option is invalid, the pick is empty or the final checks did not all pass.
        """
        from lesstests.repair.runner import ID_STYLES, CommandRunner
        from lesstests.repair.suite_repair import AloneStudy, RepairReport, Scope

        if args.max_runs is not None and args.max_runs < args.repeats:
            raise SystemExit(
                f"--max-runs {args.max_runs} is too low for the first checks. Use at least {args.repeats}, "
                "the number of --repeats."
            )
        try:
            scope = Scope(re.compile(args.scope) if args.scope is not None else None)
        except re.error as error:
            raise SystemExit(f"Invalid --scope pattern: {error}") from error
        # A previous pick can still be present after an interrupted new recording.
        layout = args.order.parent.parent / "suite.jsonl"
        if args.order.parent.name == "pick" and args.order.name == "order.txt" and layout.is_file():
            from lesstests.suite.layout import SuiteFile

            with layout.open(encoding="utf-8") as file:
                SuiteFile(file)
        order, kept = self.ids(args.order), self.ids(args.kept)
        if not kept:
            raise SystemExit(f"{args.kept} is empty. Check the output of `lesstests reduce`.")
        runner = CommandRunner(
            args.run,
            args.out / "runs",
            ID_STYLES[args.ids],
            args.before,
            args.cwd,
            args.timeout,
            args.max_runs,
            explain_missing=True,
            order=order,
            retried=self.retried(args.order),
            recorded=self.recorded(args.order),
        )
        study = AloneStudy(order, kept, scope, runner.trial, args.repeats, not_counted=runner.not_counted)
        try:
            summary = study.repair(args.out)
        except KeyboardInterrupt:
            print("Interrupted. Run repair again before using the repaired list.", file=sys.stderr)
            raise SystemExit(130) from None
        except RuntimeError as error:
            raise SystemExit(f"{error}. Check --run and the logs in {runner.folder}.") from error
        print(RepairReport(summary).markdown())
        trials = summary.get("report_runs", 0) + sum(repair["runs"] for repair in summary["repairs"])
        count = summary["repaired"]
        saving = ", no reduction after repair" if count == len(order) else ""
        print(
            f"{runner.runs} start{'s' if runner.runs != 1 else ''}, {trials} trial run{'s' if trials != 1 else ''}, "
            f"{count} of {len(order)} tests kept{saving}."
        )
        if not args.before:
            print(RepairReport.NO_RESET)
        if not summary["green"]:
            raise SystemExit(1)


class BoundaryCommand(RecordingCommand):
    """Swaps made up request values of kept tests for edges, or for random valid values, and keeps what passes."""

    name = "boundary"
    help = "try edges of the API description in the requests of kept tests and keep the ones the tests accept"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the recording, the kept tests, the output and how the values are picked."""
        parser.add_argument("--recording", type=Path, required=True, help="a folder made by lesstests record")
        RestCovOption.add_argument(parser)
        parser.add_argument("--kept", type=Path, required=True, help="text file with one kept test id per line")
        parser.add_argument("--out", type=Path, required=True, help="the folder for the report of this run")
        parser.add_argument("--store", type=Path, help="folder of test runs to reuse, by default `runs` in --out")
        parser.add_argument("--random", type=int, metavar="SEED", help="try one random valid value per candidate")
        parser.add_argument("--two-way", action="store_true", help="give the test its own value back in answers")
        parser.add_argument(
            "--final-runs", type=BenchCommand.at_least_one, default=3, help="runs of the reduced suite at the end"
        )
        parser.add_argument(
            "--list-items", type=BenchCommand.at_least_one, help="only this many items of a JSON list get new values"
        )
        parser.allow_abbrev = False
        parser.add_argument("--live", action="store_true", help="start the service for runs the store lacks")
        EnvFile.add_argument(parser)

    def run(self, args: argparse.Namespace) -> None:
        """Print the budget, run the step and write its report.

        Without `--live` the step only reads the store and stops at the first run the store lacks.

        Raises:
            ValueError: If the output folder is inside the recording.
        """
        from lesstests.boundary.boundary_value_trials import BoundaryOptions, BoundaryStudy
        from lesstests.boundary.report import BoundaryReport
        from lesstests.boundary.runs import BoundarySession, PlanRuns, RunStore
        from lesstests.record.recording_storage import Recording

        recording = Recording(args.recording.resolve())
        ids = [line.strip() for line in args.kept.read_text(encoding="utf-8").splitlines() if line.strip()]
        options = BoundaryOptions(args.random, args.two_way, args.final_runs, args.list_items)
        study = BoundaryStudy(recording, ids, options)
        out = args.out.resolve()
        if out.is_relative_to(recording.folder):
            raise ValueError("Use a boundary output folder outside the recording")
        BoundaryReport.check_output(out)
        store = RunStore.for_recording((args.store or out / "runs").resolve(), recording)
        for place, why in study.skipped.items():
            print(f"Skipped {place} because of {why}")
        print(f"{options.arm}\n{json.dumps(study.budget(store), indent=2)}", flush=True)
        restcov = RestCovOption.restcov(args, recording.meta())
        env = EnvFile.read(args.env_file)
        connect = (lambda: BoundarySession.open(recording, out, env)) if args.live else self._needs_live
        with PlanRuns(store, connect) as runs:
            result = study.run(runs)
        out.mkdir(parents=True, exist_ok=True)
        report = BoundaryReport(study, result)
        data = report.data(report.coverage(self.coverage(recording, restcov), restcov, out))
        write_private(out / "boundary.json", json.dumps(data, indent=1))
        write_private(out / "report.md", report.markdown(data))
        print(report.markdown(data))

    @staticmethod
    def _needs_live() -> Never:
        """Stop at the first test run the store does not hold.

        Raises:
            SystemExit: Always.
        """
        raise SystemExit("Pass --live to start this boundary run")


COMMANDS: tuple[Command, ...] = (
    RecordCommand(),
    RerunCommand(),
    CompareCommand(),
    AutoCommand(),
    WatchCommand(),
    HarCommand(),
    JoinCommand(),
    PostmanCommand(),
    CoverageCommand(),
    SelectCommand(),
    ReduceCommand(),
    GapsCommand(),
    WhyCommand(),
    DailyCommand(),
    DailyJvmCommand(),
    CodeCeilingCommand(),
    MergeCommand(),
    PlanCommand(),
    BenchCommand(),
    FaultsCommand(),
    FaultPlanCommand(),
    FaultRunCommand(),
    BoundaryCommand(),
    KnownBugsCommand(),
    CasesCommand(),
    HooksCommand(),
    AnswersCommand(),
    LooksCommand(),
    RepairCommand(),
)


class Parser(argparse.ArgumentParser):
    """Keep labelled values out of argument errors, including those from subcommands."""

    def error(self, message: str) -> Never:
        """Show a safe diagnostic and exit."""
        super().error(safe_message(message))


def main(argv: list[str] | None = None) -> None:
    """Run the command without echoing credentials from errors.

    Raises:
        SystemExit: When the parser or command requests an exit.
    """
    try:
        _main(argv)
    except SystemExit as error:
        if isinstance(error.code, str):
            raise SystemExit(safe_message(error.code)) from None
        raise


def _main(argv: list[str] | None) -> None:
    """Parse the command line and run the chosen command."""
    parser = Parser(prog="lesstests", description="Record REST API test suites and cut them down.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('lesstests')}")
    commands = parser.add_subparsers(dest="command", required=True)
    arguments = sys.argv[1:] if argv is None else argv
    selected = next((arg for arg in arguments if not arg.startswith("-")), None)
    for command in COMMANDS:
        subparser = commands.add_parser(command.name, help=command.help)
        if command.name == selected:
            command.add_arguments(subparser)
    args = parser.parse_args(arguments)
    command = next(command for command in COMMANDS if command.name == args.command)
    if args.command not in {
        "auto",
        "watch",
        "join",
        "reduce",
        "gaps",
        "why",
        "daily",
        "daily-jvm",
        "looks",
        "repair",
        "postman",
        "har",
        "boundary",
    }:
        command.run(args)
        return
    try:
        command.run(args)
    except (OSError, ValueError) as error:
        parser.error(f"{args.command}: {error}")


if __name__ == "__main__":
    main()
