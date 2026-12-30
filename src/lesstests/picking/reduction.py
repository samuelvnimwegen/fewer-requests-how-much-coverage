"""Reduces a recorded suite: reads the items, picks the tests and reports what the pick keeps."""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from lesstests.items.item import Item, ItemReader
from lesstests.picking.exact_solver import ExactSolver
from lesstests.picking.pool import TestPool
from lesstests.traffic.recording import Outcome, SuiteRecording


@dataclass(slots=True)
class Reduction:
    """The picked tests in run order, next to the suite they come from."""

    recording: SuiteRecording
    items: dict[str, frozenset[Item]]
    pool: TestPool
    kept: list[str]

    @property
    def silent(self) -> list[str]:
        """The dropped tests that sent no request."""
        kept = set(self.kept)
        return [test.name for test in self.recording.passed if not test.exchanges and test.name not in kept]

    def report(self) -> dict[str, Any]:
        """Count what is kept, and name the items that only one kept test has.

        Returns:
            The content of `reduction.json`.
        """
        counts = Counter(item for test in self.kept for item in self.items[test])
        return {
            "tests": {"full": len(self.pool.tests), "kept": len(self.kept)},
            "requests": {"full": self.pool.cost(self.pool.tests), "kept": self.pool.cost(self.kept)},
            "items": {"full": len(self.pool.reached(self.pool.tests)), "kept": len(counts)},
            "not_passed": {t.name: t.outcome for t in self.recording.tests if t.outcome is not Outcome.PASSED},
            "no_request": self.silent,
            "only_in": {
                test: sorted(" ".join(item) for item in self.items[test] if counts[item] == 1) for test in self.kept
            },
        }


class SuiteReducer:
    """Picks from the passed tests of one recording."""

    def __init__(self, recording: SuiteRecording, reader: ItemReader, keep: Collection[str] = ()) -> None:
        """Read the items. The tests in `keep` always stay.

        Raises:
            ValueError: If a test to keep did not pass, or no test has an item.
        """
        # A request without an answer shows no item, so nothing proves that such a test can go.
        always = {test.name for test in recording.passed if test.errors} | set(keep)
        self.recording = recording
        self.items = reader.per_test()
        self.pool = TestPool(self.items, recording.requests, always)
        if unknown := always - set(self.pool.tests):
            raise ValueError(f"{min(unknown)} is not a passed test of this recording, so it cannot be kept.")
        if not self.pool.reached(self.pool.tests):
            raise ValueError("No request of a passed test fits an operation of the API description.")

    def reduce(self, share: float | None = None) -> Reduction:
        """Find the smallest pick that keeps every item, or the best pick with this share of the tests.

        Returns:
            The pick.
        """
        solver = ExactSolver()
        picked = solver.pick(self.pool, self.pool.size_of(share)) if share else solver.smallest_cover(self.pool)
        chosen = set(picked)
        kept = [test.name for test in self.recording.passed if test.name in chosen]
        return Reduction(self.recording, self.items, self.pool, kept)
