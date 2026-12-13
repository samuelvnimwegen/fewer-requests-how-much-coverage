"""Removal of whole tests under a request budget, scored by request cases."""

import random
import statistics
from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_array, lil_array

from lesstests.cases.case import Case
from lesstests.select.selection import CoverageSelector


@dataclass(slots=True)
class KeptTests:
    """Some whole tests of a recording, with the cases and requests they keep."""

    tests: list[str]
    cases: int
    requests: int


@dataclass(slots=True)
class RandomFills:
    """Random fills of a budget, summed up."""

    fills: list[KeptTests]

    @property
    def median(self) -> float:
        """The median number of cases kept, or 0 without fills."""
        return statistics.median(fill.cases for fill in self.fills) if self.fills else 0

    @property
    def best(self) -> int:
        """The most cases one fill kept, or 0 without fills."""
        return max((fill.cases for fill in self.fills), default=0)


class CaseRemoval:
    """Keeps whole tests of one recording. A test costs the requests it sent and keeps every case it sent."""

    def __init__(self, cases: dict[str, set[Case]], requests: dict[str, int]) -> None:
        """Keep the cases and requests of each test."""
        self.tests = sorted(cases)
        self.cases = cases
        self.requests = requests

    def keep(self, tests: list[str]) -> KeptTests:
        """Count what some tests keep.

        Returns:
            The tests, sorted, with their distinct cases and their requests.
        """
        kept = set().union(*(self.cases[test] for test in tests))
        return KeptTests(sorted(tests), len(kept), sum(self.requests[test] for test in tests))

    def best(self, budget: int) -> KeptTests:
        """Solve for the most cases within the budget, then the fewest requests among those.

        Returns:
            The exact best set of whole tests.

        Raises:
            ValueError: If the budget is below zero.
            RuntimeError: If the solver finds no plan or its count differs from a recount.
        """
        if budget < 0:
            raise ValueError(f"A request budget can't be below zero, not {budget}")
        tests = [test for test in self.tests if self.requests[test] <= budget]
        found = sorted({case for test in tests for case in self.cases[test]}, key=lambda case: case.line)
        if not found:
            return self.keep([])
        index = {case: row for row, case in enumerate(found)}
        reach = lil_array((len(found), len(tests)))
        for column, test in enumerate(tests):
            for case in self.cases[test]:
                reach[index[case], column] = 1
        cost = np.r_[[self.requests[test] for test in tests], np.zeros(len(found))]
        constraints = [
            CoverageSelector.reach_constraint(csr_array(reach)),
            LinearConstraint(cost.reshape(1, -1), -np.inf, budget),
        ]
        whole, bounds = np.ones(len(cost)), Bounds(0, 1)
        options = {"mip_rel_gap": 0.0}
        most = np.r_[np.zeros(len(tests)), -np.ones(len(found))]
        first = milp(most, constraints=constraints, integrality=whole, bounds=bounds, options=options)
        if not first.success:
            raise RuntimeError(f"The removal program failed: {first.message}")
        reached = round(-first.fun)
        constraints.append(LinearConstraint(-most.reshape(1, -1), reached, np.inf))
        second = milp(cost, constraints=constraints, integrality=whole, bounds=bounds, options=options)
        if not second.success:
            raise RuntimeError(f"The request program failed: {second.message}")
        kept = self.keep([test for test, chosen in zip(tests, second.x[: len(tests)], strict=True) if chosen > 0.5])
        if kept.cases != reached or kept.requests > budget:
            raise RuntimeError("The removal program differs from a recount of its tests")
        return kept

    def random_fills(self, budget: int, draws: int, seed: int) -> RandomFills:
        """Shuffle the tests and keep each one that still fits, once per draw.

        These are random greedy fills, not uniform samples of the sets that fit.

        Returns:
            One fill per draw.

        Raises:
            ValueError: If there are no draws or the budget is below zero.
        """
        if draws < 1 or budget < 0:
            raise ValueError(
                f"Random fills need at least one draw and a budget of zero or more, not {draws} and {budget}"
            )
        rng = random.Random(seed)
        fills = []
        for _ in range(draws):
            order = list(self.tests)
            rng.shuffle(order)
            chosen, room = [], budget
            for test in order:
                if self.requests[test] <= room:
                    chosen.append(test)
                    room -= self.requests[test]
            fills.append(self.keep(chosen))
        return RandomFills(fills)
