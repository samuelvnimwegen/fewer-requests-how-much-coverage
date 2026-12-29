"""The command line of lesstests, with one class per command."""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from lesstests.api_coverage import ApiCoverage, CoverageCommand
from lesstests.benchmark import BenchCommand
from lesstests.openapi import ApiDescription
from lesstests.recording import Outcome, RecordedTest, SuiteRecording
from lesstests.repair import PickRepair
from lesstests.response_faults import FaultsCommand
from lesstests.run_comparison import CompareCommand
from lesstests.selection import ExactSolver, TestPool
from lesstests.suite_run import ResetPolicy, RunSettings, SuiteRunner
from lesstests.traffic_items import TrafficItems


class Command(Protocol):
    """One subcommand."""

    name: str
    help: str

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        ...

    def run(self, args: argparse.Namespace) -> int:
        """Do the work and give back the exit code."""
        ...


class NameList:
    """A text file with one test name per line."""

    @staticmethod
    def read(path: Path) -> list[str]:
        """Read the names.

        Returns:
            The names in file order.
        """
        return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    @staticmethod
    def write(path: Path, names: Sequence[str]) -> None:
        """Write the names."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(f"{name}\n" for name in names), encoding="utf-8")


class RecordCommand:
    """Runs the suite behind the proxy and saves every request with its test."""

    name = "record"
    help = "Run the test suite through the proxy and save its traffic"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        parser.add_argument("--upstream", required=True, help="Address of the API, like 127.0.0.1:8000")
        parser.add_argument("--port", type=int, default=0, help="Port of the proxy. The default picks a free one")
        parser.add_argument("--reset", default="", help="Shell command that puts the API back in its start state")
        parser.add_argument("--reset-when", type=ResetPolicy, choices=list(ResetPolicy), default=ResetPolicy.EVERY_TEST)
        parser.add_argument("--out", type=Path, required=True, help="Folder for the recording. Keep it private")
        parser.add_argument("command", nargs="+", metavar="-- COMMAND", help="The test command. {proxy} is its URL")

    def run(self, args: argparse.Namespace) -> int:
        """Record and print a summary.

        Returns:
            The exit code.
        """
        settings = RunSettings(args.command, args.upstream, args.port, args.reset, args.reset_when)
        recording = SuiteRunner(settings).run()
        path = recording.save(args.out)
        for old in ("kept.txt", "repaired.txt"):
            (args.out / old).unlink(missing_ok=True)
        print(
            f"Recorded {len(recording.tests)} tests, {len(recording.passed)} passed, "
            f"{sum(recording.requests.values())} requests in {recording.seconds:.1f} s: {path}"
        )
        if errors := [error for test in recording.tests for error in test.errors]:
            print(f"{len(errors)} requests got no full answer, such as {errors[0]}", file=sys.stderr)
        if recording.outside:
            print(f"{recording.outside} requests came outside every test and belong to none.")
        if linked := [test.name for test in recording.tests if self._shows_address(test, args.upstream)]:
            print(
                f"{len(linked)} tests got a link to the real address of the API, such as {linked[0]}. "
                "Requests that follow it skip the proxy and are not in the recording.",
                file=sys.stderr,
            )
        if not any(recording.requests.values()):
            if not errors:
                print("No test sent a request through the proxy. Point the tests at LESSTESTS_PROXY.", file=sys.stderr)
            return 1
        return 0

    @staticmethod
    def _shows_address(test: RecordedTest, upstream: str) -> bool:
        """Look for a link to the real address of the API in the answers of a test.

        Returns:
            True when there is one.
        """
        address = upstream.rpartition("//")[2].partition("/")[0]
        names = {address, address.replace("127.0.0.1", "localhost"), address.replace("localhost", "127.0.0.1")}
        text = b"".join(one.response.header("Location").encode() + one.response.plain for one in test.exchanges)

        # PHP writes every slash in JSON with a backslash.
        return any(f"//{name}".encode() in text.replace(b"\\/", b"/") for name in names)


class ReduceCommand:
    """Picks the smallest suite that keeps every item in the traffic, or the best suite of a given size."""

    name = "reduce"
    help = "Pick a smaller suite from a recording"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        parser.add_argument("--recording", type=Path, required=True)
        parser.add_argument("--openapi", type=Path, help="API description, which gives the exact routes")
        parser.add_argument("--keep", type=Path, help="File with tests that always stay")
        parser.add_argument("--share", type=float, help="Keep this share of the tests, like 0.5, and as much as fits")
        parser.add_argument("--paper-items", action="store_true", help="Pick on the eight criteria of the thesis")

    def run(self, args: argparse.Namespace) -> int:
        """Pick, then write `kept.txt` and `reduction.json` into the recording folder.

        Returns:
            The exit code.

        Raises:
            ValueError: If the options do not fit together, no passed test got an answer or a kept test did not pass.
        """
        if args.share is not None and not 0 < args.share <= 1:
            raise ValueError(f"--share is a part of the tests above 0 and up to 1, not {args.share}")
        if args.paper_items and not args.openapi:
            raise ValueError("--paper-items counts what an API description documents, so it needs --openapi.")
        recording = SuiteRecording.load(args.recording)
        passed = recording.passed
        if not any(test.exchanges for test in passed):
            raise ValueError("No passed test got an answer from the API, so there is nothing to pick from.")
        routes = ApiDescription.load(args.openapi) if args.openapi else None

        # A request without an answer shows no item, so nothing proves that such a test can go.
        always = {test.name for test in passed if test.errors} | set(NameList.read(args.keep) if args.keep else ())
        items = ApiCoverage(passed, routes) if routes and args.paper_items else TrafficItems(passed, routes)
        pool = TestPool(items.per_test(), recording.requests, always)
        if unknown := always - set(pool.tests):
            raise ValueError(f"{min(unknown)} did not pass in this recording, so it cannot be kept.")
        solver = ExactSolver()

        # A half rounds up, as in the thesis.
        size = max(1, int((args.share or 0) * len(passed) + 0.5))
        kept = solver.pick(pool, size) if args.share else solver.smallest_cover(pool)
        order = [test.name for test in passed if test.name in set(kept)]
        reached, total = len(pool.reached(kept)), len(pool.reached(pool.tests))
        report = {
            "tests": {"full": len(passed), "kept": len(kept)},
            "requests": {"full": pool.cost(pool.tests), "kept": pool.cost(kept)},
            "items": {"full": total, "kept": reached},
            "not_passed": {test.name: test.outcome for test in recording.tests if test.outcome is not Outcome.PASSED},
            "reasons": self._reasons(pool, order),
        }
        NameList.write(args.recording / "kept.txt", order)
        (args.recording / "repaired.txt").unlink(missing_ok=True)
        (args.recording / "reduction.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        print(
            f"Kept {len(kept)} of {len(passed)} tests, {pool.cost(kept)} of {pool.cost(pool.tests)} requests "
            f"and {reached} of {total} items: {args.recording / 'kept.txt'}"
        )
        if left_out := len(recording.tests) - len(passed):
            print(f"{left_out} tests did not pass and are not in the pick. reduction.json names them.")
        if silent := [test for test in passed if not test.exchanges and test.name not in always]:
            print(f"{len(silent)} tests sent no request, so they are not in the pick. Use --keep to hold them.")
        return 0

    @staticmethod
    def _reasons(pool: TestPool, kept: Sequence[str]) -> dict[str, list[str]]:
        """List for every kept test the items that no other kept test has.

        Returns:
            The items by test, as text.
        """
        holders: dict[object, list[str]] = {}
        for test in kept:
            for item in pool.items[test]:
                holders.setdefault(item, []).append(test)
        own: dict[str, list[str]] = {test: [] for test in kept}
        for item, tests in holders.items():
            if len(tests) == 1 and isinstance(item, tuple):
                own[tests[0]].append(" ".join(item))
        return {test: sorted(items) for test, items in own.items()}


class RepairCommand:
    """Runs the pick alone and adds back the tests it needs."""

    name = "repair"
    help = "Check that the picked tests pass on their own and add back what they need"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        parser.add_argument("--recording", type=Path, required=True, help="Folder that `reduce` wrote kept.txt into")

    def run(self, args: argparse.Namespace) -> int:
        """Repair the pick and write `repaired.txt`.

        Returns:
            The exit code, 1 when a picked test stays red.
        """
        recording = SuiteRecording.load(args.recording)
        runner = SuiteRunner(RunSettings(**recording.settings))
        order = [test.name for test in recording.passed]
        repair = PickRepair(order, lambda tests: runner.run(tests).red(tests))
        kept = NameList.read(args.recording / "kept.txt")
        repaired = repair.repair(kept)
        NameList.write(args.recording / "repaired.txt", repaired)
        print(
            f"The pick has {len(repaired)} tests after {repair.runs} runs, {len(repaired) - len(kept)} added back: "
            f"{args.recording / 'repaired.txt'}"
        )
        if not runner.settings.reset:
            print(
                "There is no --reset command. If the suite does not start a fresh API itself, "
                "the pick may lean on data of earlier runs.",
                file=sys.stderr,
            )
        for test in repair.unrepaired:
            print(f"{test} stays red without the full suite.", file=sys.stderr)
        return 1 if repair.unrepaired else 0


class AutoCommand(RecordCommand):
    """Records, reduces and repairs in one go."""

    name = "auto"
    help = "Record, reduce and repair in one go"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options of `record` and the API description."""
        parser.add_argument("--openapi", type=Path, help="API description, which gives the exact routes")
        super().add_arguments(parser)

    def run(self, args: argparse.Namespace) -> int:
        """Run the three steps and stop at the first that fails.

        Returns:
            The exit code.
        """
        steps = argparse.Namespace(recording=args.out, openapi=args.openapi, keep=None, share=None, paper_items=False)
        return super().run(args) or ReduceCommand().run(steps) or RepairCommand().run(steps)


COMMANDS: tuple[Command, ...] = (
    AutoCommand(),
    RecordCommand(),
    ReduceCommand(),
    RepairCommand(),
    CoverageCommand(),
    FaultsCommand(),
    BenchCommand(),
    CompareCommand(),
)


def main(arguments: Sequence[str] | None = None) -> None:
    """Run one command. A known problem prints one line instead of a traceback."""
    parser = argparse.ArgumentParser(prog="lesstests", description=__doc__)
    subparsers = parser.add_subparsers(required=True, metavar="COMMAND")
    for command in COMMANDS:
        subparser = subparsers.add_parser(command.name, help=command.help)
        command.add_arguments(subparser)
        subparser.set_defaults(run=command.run)
    args = parser.parse_args(arguments)
    try:
        sys.exit(args.run(args))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"lesstests: {error}")
