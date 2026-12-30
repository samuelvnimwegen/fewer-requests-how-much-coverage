"""The `reduce` command."""

import argparse
import json
from pathlib import Path

from lesstests.items.api_coverage import ApiCoverage
from lesstests.items.traffic_items import TrafficItems
from lesstests.running.journal import ResetPolicy
from lesstests.traffic.openapi import ApiDescription
from lesstests.traffic.recording import NameList, SuiteRecording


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
        from lesstests.picking.reduction import SuiteReducer

        if args.share is not None and not 0 < args.share <= 1:
            raise ValueError(f"--share is a part of the tests above 0 and up to 1, not {args.share}")
        if args.paper_items and not args.openapi:
            raise ValueError("--paper-items counts what an API description documents, so it needs --openapi.")
        recording = SuiteRecording.load(args.recording)
        passed = recording.passed
        if not any(test.exchanges for test in passed):
            raise ValueError("No passed test got an answer from the API, so there is nothing to pick from.")
        routes = ApiDescription.load(args.openapi) if args.openapi else None
        keep = NameList.read(args.keep) if args.keep else ()
        reader = ApiCoverage(passed, routes) if routes and args.paper_items else TrafficItems(passed, routes)
        reduction = SuiteReducer(recording, reader, keep).reduce(args.share)
        report = reduction.report()
        NameList.write(args.recording / "kept.txt", reduction.kept)
        (args.recording / "repaired.txt").unlink(missing_ok=True)
        (args.recording / "reduction.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        tests, requests, items = report["tests"], report["requests"], report["items"]
        print(
            f"Kept {tests['kept']} of {tests['full']} tests, {requests['kept']} of {requests['full']} requests "
            f"and {items['kept']} of {items['full']} items: {args.recording / 'kept.txt'}"
        )
        if left_out := len(recording.tests) - len(passed):
            print(f"{left_out} tests did not pass and are not in the pick. reduction.json names them.")
            if recording.settings.get("reset") and recording.settings.get("reset_when") != ResetPolicy.ONCE:
                print("Do they pass in a normal run? Then they may need earlier tests. Try --reset-when once.")
        if silent := reduction.silent:
            print(f"{len(silent)} tests sent no request, so they are not in the pick. reduction.json names them.")
        return 0
