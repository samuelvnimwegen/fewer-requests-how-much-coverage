"""The command line of lesstests, with one class per command."""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from lesstests.api_coverage import ApiCoverage, CoverageCommand
from lesstests.benchmark import BenchCommand
from lesstests.openapi import ApiDescription
from lesstests.recording import NameList, Outcome, SuiteRecording
from lesstests.repair import PickRepair
from lesstests.response_faults import FaultsCommand
from lesstests.run_comparison import CompareCommand
from lesstests.suite_run import ResetPolicy, RunSettings, SuiteRunner
from lesstests.traffic_items import TrafficItems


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
            print(f"Check that the API runs at {args.upstream}.", file=sys.stderr)
        if recording.outside:
            print(f"{recording.outside} requests came outside every test and belong to none.")
        if not any(recording.requests.values()):
            if not errors:
                print(
                    "No test sent a request through the proxy. Point the tests at LESSTESTS_PROXY, or start the proxy "
                    "on their fixed port with --port. An app inside the test process needs a real port first.",
                    file=sys.stderr,
                )
            return 1
        return 0


class ReduceCommand:
    """Picks the smallest suite that keeps every item in the traffic, or the best suite of a given size."""

    name = "reduce"
    help = "Pick a smaller suite from a recording"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        parser.add_argument("--recording", type=Path, required=True)
        self.add_pick_options(parser)

    @staticmethod
    def add_pick_options(parser: argparse.ArgumentParser) -> None:
        """Add the options that say what to pick, which `auto` has too."""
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
        from lesstests.selection import ExactSolver, TestPool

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
        per_test = items.per_test()
        pool = TestPool(per_test, recording.requests, always)
        if unknown := always - set(pool.tests):
            raise ValueError(f"{min(unknown)} is not a passed test of this recording, so it cannot be kept.")
        if not (total := len(pool.reached(pool.tests))):
            raise ValueError("No request of a passed test fits an operation of the API description.")
        solver = ExactSolver()

        # A half rounds up, as in the thesis.
        size = max(1, int((args.share or 0) * len(passed) + 0.5))
        chosen = set(solver.pick(pool, size) if args.share else solver.smallest_cover(pool))
        kept = [test.name for test in passed if test.name in chosen]
        counts = Counter(item for test in kept for item in per_test[test])
        full_cost, kept_cost = pool.cost(pool.tests), pool.cost(kept)
        silent = [test.name for test in passed if not test.exchanges and test.name not in chosen]
        report = {
            "tests": {"full": len(passed), "kept": len(kept)},
            "requests": {"full": full_cost, "kept": kept_cost},
            "items": {"full": total, "kept": len(counts)},
            "not_passed": {test.name: test.outcome for test in recording.tests if test.outcome is not Outcome.PASSED},
            "no_request": silent,
            "only_in": {test: sorted(" ".join(item) for item in per_test[test] if counts[item] == 1) for test in kept},
        }
        NameList.write(args.recording / "kept.txt", kept)
        (args.recording / "repaired.txt").unlink(missing_ok=True)
        (args.recording / "reduction.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        print(
            f"Kept {len(kept)} of {len(passed)} tests, {kept_cost} of {full_cost} requests "
            f"and {len(counts)} of {total} items: {args.recording / 'kept.txt'}"
        )
        if left_out := len(recording.tests) - len(passed):
            print(f"{left_out} tests did not pass and are not in the pick. reduction.json names them.")
            if recording.settings.get("reset") and recording.settings.get("reset_when") != ResetPolicy.ONCE:
                print("Do they pass in a normal run? Then they may need earlier tests. Try --reset-when once.")
        if silent:
            print(f"{len(silent)} tests sent no request, so they are not in the pick. reduction.json names them.")
        return 0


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
        """Add the options of `record` and `reduce`."""
        ReduceCommand.add_pick_options(parser)
        super().add_arguments(parser)

    def run(self, args: argparse.Namespace) -> int:
        """Run the three steps and stop at the first that fails.

        Returns:
            The exit code.
        """
        # A wrong description should show before the recording, which can take long.
        if args.openapi:
            ApiDescription.load(args.openapi)
        args.recording = args.out
        return super().run(args) or ReduceCommand().run(args) or RepairCommand().run(args)


COMMANDS = (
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
