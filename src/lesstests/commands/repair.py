"""The `repair` command."""

import argparse
import sys
from pathlib import Path

from lesstests.picking.repair import PickRepair
from lesstests.running.journal import RunSettings
from lesstests.running.suite_runner import SuiteRunner
from lesstests.traffic.recording import NameList, SuiteRecording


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
