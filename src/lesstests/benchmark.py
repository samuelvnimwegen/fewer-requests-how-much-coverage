"""Measure the cost of the full suite and the pick."""

import argparse
from pathlib import Path
from statistics import median

from lesstests.recording import SuiteRecording
from lesstests.suite_run import RunSettings, SuiteRunner


class RecordedSuite:
    """The original run, the current pick and the runner for both measurements."""

    def __init__(self, folder: Path) -> None:
        """Prefer the repaired pick when it exists.

        Raises:
            ValueError: If the pick contains a test that did not pass in this recording.
        """
        self.recording = SuiteRecording.load(folder)
        self.runner = SuiteRunner(RunSettings(**self.recording.settings))
        self.passed = [test.name for test in self.recording.passed]
        repaired = folder / "repaired.txt"
        path = repaired if repaired.exists() else folder / "kept.txt"
        self.pick = [name for name in path.read_text(encoding="utf-8").splitlines() if name.strip()]
        if unknown := set(self.pick) - set(self.passed):
            raise ValueError(f"{min(unknown)} did not pass in this recording.")


class BenchCommand:
    """Times the full suite and the pick in alternating order."""

    name = "bench"
    help = "Compare time, requests and resets for the full suite and the pick"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the recording and the number of measured rounds."""
        parser.add_argument("--recording", type=Path, required=True)
        parser.add_argument("--rounds", type=int, default=3, help="Pairs of runs after one full warmup")

    def run(self, args: argparse.Namespace) -> int:
        """Run both lists and print the difference between their medians.

        Returns:
            Zero on success.

        Raises:
            ValueError: If there is no measured round.
            RuntimeError: If a test that passed before no longer passes.
        """
        if args.rounds < 1:
            raise ValueError("Choose at least one round.")
        suite = RecordedSuite(args.recording)
        samples: dict[str, list[tuple[float, int, int]]] = {"full": [], "pick": []}
        suite.runner.run()
        order = ["full", "pick"]
        for _ in range(args.rounds):
            for label in order:
                only = suite.pick if label == "pick" else None
                run = suite.runner.run(only=only)
                if red := run.red(suite.passed if only is None else only):
                    raise RuntimeError(f"{red[0]} did not pass in the {label} run.")
                requests = sum(len(test.exchanges) + len(test.errors) for test in run.tests) + run.outside
                samples[label].append((run.seconds, requests, run.resets))
            order.reverse()
        print(f"Medians over {args.rounds} rounds")
        for index, unit in enumerate(("seconds", "requests", "resets")):
            full, pick = (median(row[index] for row in samples[label]) for label in ("full", "pick"))
            percent = f" ({(full - pick) / full:.1%})" if full else ""
            print(f"{unit}: full {full:.6g}, pick {pick:.6g}, saved {full - pick:.6g}{percent}")
        return 0
