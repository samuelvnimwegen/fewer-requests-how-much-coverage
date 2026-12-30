"""The `faults` command."""

import argparse
import json
import random
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict
from functools import partial
from pathlib import Path
from statistics import mean

from lesstests.items.routes import LearnedRoutes
from lesstests.measuring.recorded_suite import RecordedSuite
from lesstests.measuring.response_faults import ResponseFault
from lesstests.traffic.recording import Outcome


class FaultsCommand:
    """Checks how often a fault caught by the suite is still caught by the pick."""

    name = "faults"
    help = "Plant faults in API answers and count how many the pick catches"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the recording and sampling options."""
        parser.add_argument("--recording", type=Path, required=True)
        parser.add_argument("--count", type=int, default=10, help="Maximum number of full suite runs")
        parser.add_argument("--seed", type=int, default=0)

    def run(self, args: argparse.Namespace) -> int:
        """Run the full suite once per fault and save which tests caught it.

        Returns:
            Zero on success.

        Raises:
            ValueError: If the requested number of faults is not positive.
        """
        if args.count < 1:
            raise ValueError("Choose at least one fault.")
        suite = RecordedSuite(args.recording)
        exchanges = [e for test in suite.recording.passed for e in test.exchanges]
        routes = LearnedRoutes(exchanges)
        possible: dict[ResponseFault, None] = {}
        for exchange in exchanges:
            # The proxy forwards event streams before it can call change.
            if exchange.response.header("Content-Type").lower().startswith("text/event-stream"):
                continue
            fault = ResponseFault(routes.route(exchange.request), exchange.response.status)
            possible[fault] = None
            possible.update((edit, None) for edit, *_ in fault.edits([exchange.response.json], 0))
        rng = random.Random(args.seed)
        passed = set(suite.passed)
        catches: dict[ResponseFault, set[str]] = {}
        for fault in self._draw(list(possible), rng, args.count):
            run = suite.runner.run(change=partial(fault.change, routes))

            # A runner that stops on the first failure leaves later tests untried.
            catches[fault] = passed & {test.name for test in run.tests if test.outcome is Outcome.FAILED}
        full = sum(bool(red) for red in catches.values())
        picked = sum(not red.isdisjoint(suite.pick) for red in catches.values())
        draws = [rng.sample(suite.passed, len(suite.pick)) for _ in range(30)]
        average = mean(sum(not red.isdisjoint(draw) for red in catches.values()) for draw in draws)
        trials = [asdict(fault) | {"caught_by": sorted(red)} for fault, red in catches.items()]
        report = {"seed": args.seed, "count": len(trials), "full": full, "pick": picked, "random_mean": average}
        report["faults"] = trials
        (args.recording / "faults.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        print(f"Of {len(trials)} faults, full caught {full}, pick {picked}, mean of 30 random picks {average:.2f}.")
        return 0

    @staticmethod
    def _draw(faults: list[ResponseFault], rng: random.Random, count: int) -> Iterator[ResponseFault]:
        """Prefer the least sampled kinds and routes, breaking ties at random.

        Yields:
            Each selected fault once.
        """
        rng.shuffle(faults)
        kinds, routes = Counter[str](), Counter[str]()
        for _ in range(min(count, len(faults))):
            fault = min(faults, key=lambda f: (kinds[f.kind], routes[f.route]))
            faults.remove(fault)
            kinds[fault.kind] += 1
            routes[fault.route] += 1
            yield fault
