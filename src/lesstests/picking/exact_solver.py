"""Finds the best pick there is, as an integer program."""

from typing import Any

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import eye_array, hstack

from lesstests.picking.pool import TestPool


class ExactSolver:
    """Solves both questions as an integer program. A tie goes to the pick with the fewest requests."""

    def smallest_cover(self, pool: TestPool) -> list[str]:
        """Find the fewest tests that reach every item of the pool.

        Returns:
            The picked tests, sorted.
        """
        reach, weights = pool.reach_matrix()
        covered = [LinearConstraint(reach, 1, np.inf)] if len(weights) else []
        size = round(self._solve(pool, np.ones(len(pool.tests)), covered).sum())
        same_size = LinearConstraint(np.ones((1, len(pool.tests))), size, size)
        return self._names(pool, self._solve(pool, self._requests(pool), [*covered, same_size]))

    def pick(self, pool: TestPool, size: int) -> list[str]:
        """Find the tests of this number that reach the most items.

        Returns:
            The picked tests, sorted.
        """
        reach, weights = pool.reach_matrix()
        tests, groups = len(pool.tests), len(weights)

        # The columns are the tests and then the groups. A group only counts when a picked test reaches it.
        counted = LinearConstraint(hstack([-reach, eye_array(groups)], format="csr"), -np.inf, 0)
        number = LinearConstraint(np.r_[np.ones(tests), np.zeros(groups)].reshape(1, -1), size, size)
        gain = np.r_[np.zeros(tests), weights]
        most = round(gain @ self._solve(pool, -gain, [counted, number]))
        keep = LinearConstraint(gain.reshape(1, -1), most, np.inf)
        cost = np.r_[self._requests(pool), np.zeros(groups)]
        return self._names(pool, self._solve(pool, cost, [counted, number, keep]))

    @staticmethod
    def _requests(pool: TestPool) -> np.ndarray:
        return np.array([pool.requests[test] for test in pool.tests], dtype=float)

    @staticmethod
    def _names(pool: TestPool, chosen: np.ndarray) -> list[str]:
        return [test for test, one in zip(pool.tests, chosen, strict=False) if one]

    @staticmethod
    def _solve(pool: TestPool, cost: np.ndarray, constraints: list[LinearConstraint]) -> np.ndarray:
        """Minimize the cost over whole numbers, with the tests in `always` fixed to one.

        Returns:
            Zero or one per column.

        Raises:
            ValueError: If the solver finds no answer.
        """
        lowest = np.zeros(len(cost))
        lowest[: len(pool.tests)] = [test in pool.always for test in pool.tests]
        options: Any = {"mip_rel_gap": 0.0}
        result = milp(
            cost,
            constraints=constraints,
            integrality=np.ones(len(cost)),
            bounds=Bounds(lowest, 1),  # pyright: ignore[reportArgumentType]
            options=options,
        )
        if not result.success:
            raise ValueError(f"No pick fits: {result.message}")
        return np.round(result.x)
