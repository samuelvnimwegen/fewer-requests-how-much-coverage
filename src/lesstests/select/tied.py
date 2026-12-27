"""Draws other picks that are exactly as good as Selected, so a report can show what the solver's choice decides."""

import random
from dataclasses import dataclass
from typing import Self

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_array, hstack

from lesstests.select.selection import CoverageMatrix
from lesstests.select.solver_constraints import reach_constraint
from lesstests.subject.java import JavaTest


@dataclass(frozen=True, slots=True)
class PickWorth:
    """What Select counts of a pick: its tests, the items they reach together and the requests they send.

    Two picks are tied when their worths are equal.
    """

    tests: int
    items: int
    requests: int

    @classmethod
    def of(cls, matrix: CoverageMatrix[JavaTest], tests: list[JavaTest]) -> Self:
        """Count a pick from the pool of the matrix.

        Returns:
            The worth of the pick.

        Raises:
            ValueError: If a test of the pick is not in the pool.
        """
        picked = set(tests)
        rows = [number for number, test in enumerate(matrix.tests) if test in picked]
        if len(rows) != len(picked):
            raise ValueError(f"{len(picked) - len(rows)} tests of the pick are not in the pool")
        reached = {item for row in rows for item in matrix.reaches[row]}
        return cls(len(rows), len(reached), sum(matrix.requests[row] for row in rows))

    def __str__(self) -> str:
        """Write the three counts for an error message.

        Returns:
            The worth as text.
        """
        return f"{self.tests} tests, {self.items} items and {self.requests} requests"


class TiedPicks:
    """Draw a pick with the same worth as Selected: as many tests, as many items, as many requests.

    A draw gives every test a random weight from its seed and takes the tied pick with the lowest total weight.
    Every tied pick can be drawn, but not with the same chance, so the draws are not an even sample of the tied picks.
    The three counts are the program of the filling rule `fewest-requests`, so a study refuses any other rule.
    """

    name = "tied"
    seeded = True

    def __init__(self, seconds: float = 600.0) -> None:
        """Keep the time one draw may take before it is an error."""
        self._seconds = seconds

    def draw(self, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int) -> list[JavaTest]:
        """Draw one tied pick. It can be Selected itself.

        Returns:
            The tied pick, sorted.

        Raises:
            ValueError: If the drawn pick is not tied with Selected.
        """
        worth = PickWorth.of(matrix, selected)

        # Random draws from the same seed, so tied draw n and Random draw n of a study are linked. The docs say so.
        rng = random.Random(seed)
        weights = [rng.random() for _ in matrix.tests]
        tests = self._lightest(matrix, worth, weights)
        drawn = PickWorth.of(matrix, tests)
        if drawn != worth:
            raise ValueError(f"A tied pick must have {worth} like Selected, but this one has {drawn}")
        return tests

    def _lightest(self, matrix: CoverageMatrix[JavaTest], worth: PickWorth, weights: list[float]) -> list[JavaTest]:
        """Solve one integer program: the lowest total weight among the picks with this worth.

        Returns:
            The picked tests, sorted.

        Raises:
            RuntimeError: If the solver finds no plan or does not prove the lowest weight in time.
        """
        tests, items = len(matrix.tests), len(matrix.items)
        if worth.tests == 0:
            return []
        no_items = np.zeros(items)
        count = np.r_[np.ones(tests), no_items].reshape(1, -1)
        sent = np.r_[np.asarray(matrix.requests, dtype=float), no_items].reshape(1, -1)
        constraints = [
            LinearConstraint(count, worth.tests, worth.tests),
            LinearConstraint(sent, worth.requests, worth.requests),
        ]
        if items:
            constraints += self._item_constraints(matrix, worth.items)

        # A relative gap of zero makes the solver prove the lowest weight, up to its absolute tolerance of 1e-6.
        # Without it the pick would hang on where the search stops inside the default gap.
        found = milp(
            np.r_[weights, no_items],
            constraints=constraints,
            integrality=np.r_[np.ones(tests), no_items],
            bounds=Bounds(0, 1),
            options={"mip_rel_gap": 0.0, "time_limit": self._seconds},
        )

        # Status 1 is the time limit. A pick found by then is tied but not proven the lightest, so it is not a draw.
        if found.status == 1:
            raise RuntimeError(f"The tied pick was not proven the lightest in {self._seconds:g} seconds")
        if not found.success:
            raise RuntimeError(f"The tied pick program failed: {found.message}")
        return sorted(test for test, chosen in zip(matrix.tests, found.x[:tests], strict=True) if chosen > 0.5)

    @staticmethod
    def _item_constraints(matrix: CoverageMatrix[JavaTest], wanted: int) -> list[LinearConstraint]:
        """Make each item variable 1 exactly when a picked test reaches the item, and ask for `wanted` items.

        Returns:
            The constraint blocks.
        """
        tests, items = len(matrix.tests), len(matrix.items)
        by_test = [test for test, reached in enumerate(matrix.reaches) for _ in reached]
        by_item = [item for reached in matrix.reaches for item in reached]
        pairs = np.arange(len(by_test))
        ones = np.ones(len(by_test))
        reach = csr_array((ones, (by_item, by_test)), shape=(items, tests))
        test_of = csr_array((ones, (pairs, by_test)), shape=(len(pairs), tests))
        item_of = csr_array((ones, (pairs, by_item)), shape=(len(pairs), items))
        count = np.r_[np.zeros(tests), np.ones(items)].reshape(1, -1)

        # The first block lets an item count only when a picked test reaches it. The second makes it count then.
        # Without the second a pick that reaches more items than Selected could pass as tied.
        return [
            reach_constraint(reach),
            LinearConstraint(hstack([test_of, -item_of], format="csr"), -np.inf, 0),
            LinearConstraint(count, wanted, wanted),
        ]
