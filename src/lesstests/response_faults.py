"""Measure which planted response faults the full suite and the pick catch."""

import argparse
import json
import random
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from functools import partial
from http import HTTPStatus
from pathlib import Path
from statistics import mean
from typing import Any

from lesstests.benchmark import RecordedSuite
from lesstests.http_exchange import Exchange, HttpResponse
from lesstests.recording import Outcome
from lesstests.traffic_items import LearnedRoutes


@dataclass(frozen=True, slots=True)
class ResponseFault:
    """One edit at one field of a route and status. None in a path matches every list entry."""

    route: str
    status: int
    kind: str = "wrong status"
    path: tuple[str | None, ...] = ()

    def edits(self, parent: Any, key: str | int) -> Iterator[tuple["ResponseFault", Any, str | int, Any]]:
        """Find the possible edits in this part of an answer.

        Yields:
            A fault, the container, the key and the replacement. None removes a field.
        """
        value = parent[key]
        if isinstance(key, str):
            yield replace(self, kind="missing field"), parent, key, None
        if isinstance(value, dict):
            for name in value:
                yield from replace(self, path=(*self.path, name)).edits(value, name)
        elif isinstance(value, list) and value:
            yield replace(self, kind="empty list"), parent, key, []
            entry = replace(self, path=(*self.path, None))
            for index in range(len(value)):
                yield from entry.edits(value, index)
        elif isinstance(value, bool):
            yield replace(self, kind="wrong value"), parent, key, not value
        elif isinstance(value, str | int | float):
            identifier = isinstance(key, str) and (key.lower() == "id" or key.endswith("Id"))
            if identifier and isinstance(value, str | int):
                changed = self._wrong_id(value) if isinstance(value, str) else value + 1
                yield replace(self, kind="wrong id"), parent, key, changed
            elif isinstance(value, str):
                changed = "other" if value == "changed" else "changed"
                yield replace(self, kind="wrong value"), parent, key, changed
            elif value + 1 != value:
                yield replace(self, kind="wrong value"), parent, key, value + 1

    @staticmethod
    def _wrong_id(value: str) -> str:
        """Change the last letter or digit.

        Returns:
            A different id with the same shape when possible.
        """
        if not (match := re.search("[0-9a-zA-Z]", value[::-1])):
            return value + "1"
        index = len(value) - match.start() - 1
        char = value[index]
        pair = "01" if char.isdigit() else "AB" if char.isupper() else "ab"
        return value[:index] + (pair[1] if char == pair[0] else pair[0]) + value[index + 1 :]

    def change(self, routes: LearnedRoutes, exchange: Exchange) -> HttpResponse:
        """Plant this fault in every matching answer.

        Returns:
            The edited answer or the original when nothing matched.
        """
        answer = exchange.response
        if self.status != answer.status or self.route != routes.route(exchange.request):
            return answer
        if self.kind == "wrong status":
            status = HTTPStatus.BAD_REQUEST if 200 <= answer.status < 300 else HTTPStatus.OK
            return replace(answer, status=status.value, reason=status.phrase)
        root = [answer.json]
        edits = ResponseFault(self.route, self.status).edits(root, 0)
        matches = [(parent, key, value) for fault, parent, key, value in edits if fault == self]
        if not matches:
            return answer
        for parent, key, value in matches:
            if value is None:
                del parent[key]
            else:
                parent[key] = value
        headers = tuple(h for h in answer.headers if h[0].lower() not in ("content-encoding", "content-length"))
        return replace(answer, headers=headers, body=json.dumps(root[0]).encode())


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
