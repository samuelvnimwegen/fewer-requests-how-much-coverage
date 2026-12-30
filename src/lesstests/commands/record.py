"""The `record` command."""

import argparse
import sys
from pathlib import Path

from lesstests.running.journal import ResetPolicy, RunSettings
from lesstests.running.suite_runner import SuiteRunner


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
