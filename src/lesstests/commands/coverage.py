"""The `coverage` command."""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from statistics import fmean

from lesstests.items.api_coverage import ApiCoverage
from lesstests.items.item import Item
from lesstests.traffic.openapi import ApiDescription
from lesstests.traffic.recording import RecordedTest, SuiteRecording


class CoverageCommand:
    """Prints what the suite covers, and what smaller suites of the same size keep."""

    name = "coverage"
    help = "Count what the suite covers of the API description and compare smaller suites"
    SHARES = (0.75, 0.5, 0.25)
    SEEDS = range(30)

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options."""
        parser.add_argument("--recording", type=Path, required=True)
        parser.add_argument("--openapi", type=Path, required=True, help="API description in JSON or YAML")
        parser.add_argument(
            "--compare",
            nargs="+",
            choices=["random", "greedy", "fast++"],
            help="Compare reduce with these picks of the same size. Random and FAST++ show the mean of 30 seeds",
        )

    def run(self, args: argparse.Namespace) -> int:
        """Print the counts of the tests that passed, and the comparison when asked.

        Returns:
            The exit code, 1 when the traffic does not fit the description.
        """
        recording = SuiteRecording.load(args.recording)
        coverage = ApiCoverage(recording.passed, ApiDescription.load(args.openapi))
        items = coverage.per_test()
        covered: set[Item] = set().union(*items.values())
        if not covered:
            print("No request of a passed test fits an operation of the API description.", file=sys.stderr)
            return 1
        requests = sum(len(test.exchanges) for test in recording.passed)
        print(f"{len(items)} of {len(recording.tests)} tests passed, with {requests} requests.\n")
        seen, documented = (Counter(item[0] for item in group) for group in (covered, coverage.documented))
        for criterion in ApiCoverage.CRITERIA:
            print(f"{criterion:<16}{seen[criterion]:>5} of {documented[criterion]}")
        print(f"{'all':<16}{len(covered):>5} of {len(coverage.documented)}")
        if args.compare:
            self._compare(recording, items, args.compare)
        return 0

    def _compare(self, recording: SuiteRecording, items: dict[str, frozenset[Item]], names: list[str]) -> None:
        from lesstests.picking.baselines import FastPlusPlusPicker, GreedyPicker, RandomPicker
        from lesstests.picking.exact_solver import ExactSolver
        from lesstests.picking.pool import Picker, TestPool

        pool = TestPool(items, recording.requests)
        texts = {test.name: self._text(test) for test in recording.passed} if "fast++" in names else {}
        sizes = [pool.size_of(share) for share in self.SHARES]
        pickers: dict[str, Sequence[Picker]] = {
            "reduce": [ExactSolver()],
            "random": [RandomPicker(seed) for seed in self.SEEDS],
            "greedy": [GreedyPicker()],
            "fast++": [FastPlusPlusPicker(texts, seed) for seed in self.SEEDS],
        }
        print("\nitems kept" + "".join(f"{f'{size} tests':>12}" for size in sizes))
        for name in ["reduce", *names]:
            kept = [fmean(len(pool.reached(picker.pick(pool, size))) for picker in pickers[name]) for size in sizes]
            print(f"{name:<10}" + "".join(f"{count:>12.1f}" for count in kept))

    @staticmethod
    def _text(test: RecordedTest) -> str:
        requests = [exchange.request for exchange in test.exchanges]
        return "\n".join(f"{one.method} {one.target} {one.body.decode(errors='replace')}" for one in requests)
