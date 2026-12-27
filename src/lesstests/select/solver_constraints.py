"""The constraints of the selection programs: coverage, budget and prerequisites."""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any, Self

import numpy as np
from scipy.optimize import LinearConstraint
from scipy.sparse import csr_array, eye, hstack


def prerequisite_rows[T](tests: list[T], requires: Collection[tuple[T, T]], variables: int) -> LinearConstraint:
    """Require each selected test's prerequisites in the same solution.

    Returns:
        One inequality per edge, with zero columns for any item indicators.
    """
    index = {test: i for i, test in enumerate(tests)}
    columns = [index[test] for pair in requires for test in pair]
    rows = np.repeat(np.arange(len(requires)), 2)
    matrix = csr_array((np.tile([1.0, -1.0], len(requires)), (rows, columns)), shape=(len(requires), variables))
    return LinearConstraint(matrix, -np.inf, 0)


def reach_constraint(incidence: csr_array) -> LinearConstraint:
    """Count an item only if a chosen test reaches it.

    Returns:
        One constraint per row of the item by test matrix.
    """
    assert incidence.shape is not None
    rows = hstack([-incidence, eye(incidence.shape[0])], format="csr")
    return LinearConstraint(rows, -np.inf, 0)


@dataclass(frozen=True, slots=True)
class BudgetConstraints:
    """The rows of a budget program. Its columns are the tests and then the items."""

    tests: int
    items: int
    rows: list[LinearConstraint]

    @classmethod
    def build[T](
        cls, tests: list[T], reaches: list[list[int]], items: int, size: int, requires: Collection[tuple[T, T]] = ()
    ) -> Self:
        """Item i counts only when a picked test reaches it, and exactly `size` tests are picked.

        Returns:
            The reach rows, the size row and any prerequisite rows.
        """
        rows = [item for reached in reaches for item in reached]
        columns = np.repeat(np.arange(len(tests)), [len(reached) for reached in reaches])
        reach = csr_array((np.ones(len(rows)), (rows, columns)), shape=(items, len(tests)))
        reach.data.fill(1)
        count = np.concatenate([np.ones(len(tests)), np.zeros(items)]).reshape(1, -1)
        constraints = [reach_constraint(reach), LinearConstraint(count, size, size)]
        if requires:
            constraints.append(prerequisite_rows(tests, requires, len(tests) + items))
        return cls(len(tests), items, constraints)

    def keep_items(self, reached: int) -> LinearConstraint:
        """Hold the number of items for the second program.

        Returns:
            One row that asks for at least `reached` items.
        """
        return LinearConstraint(
            np.concatenate([np.zeros(self.tests), np.ones(self.items)]).reshape(1, -1), reached, np.inf
        )


@dataclass(frozen=True, slots=True)
class CoverConstraints:
    """The rows of a cover program. Its columns are the tests and then any indicators of traffic groups."""

    tests: int
    indicators: int
    rows: list[LinearConstraint]

    @classmethod
    def build[T](
        cls,
        tests: list[T],
        reached: list[Collection[Any]],
        items: list[Any],
        groups: Counter[frozenset[T]],
        required: int,
        requires: Collection[tuple[T, T]] = (),
    ) -> Self:
        """Ask for every item, and for `required` of the traffic items that the groups of witnesses count.

        Returns:
            The coverage rows, any prerequisite rows and any rows for a part of the traffic.

        Raises:
            ValueError: If no test reaches one of the items.
        """
        partial = 0 < required < groups.total()
        variables = len(tests) + (len(groups) if partial else 0)
        index = {item: number for number, item in enumerate(items)}
        rows: list[int] = []
        cols: list[int] = []
        for column, held in enumerate(reached):
            for item in held:
                if item in index:
                    rows.append(index[item])
                    cols.append(column)
        columns = {test: i for i, test in enumerate(tests)}
        for i, group in enumerate(groups):
            for test in group:
                rows.append(len(items) + i)
                cols.append(columns[test])
        weights = np.ones(len(rows))
        if partial:
            rows.extend(range(len(items), len(items) + len(groups)))
            cols.extend(range(len(tests), variables))
            weights = np.r_[weights, -np.ones(len(groups))]
        covered = csr_array((weights, (rows, cols)), shape=(len(items) + len(groups), variables))

        # A repeated item in one test is still one witness.
        np.minimum(covered.data, 1, out=covered.data)
        unreachable = [items[row] for row in range(len(items)) if covered.indptr[row] == covered.indptr[row + 1]]
        if unreachable:
            raise ValueError(f"No candidate reaches {len(unreachable)} target items, such as {unreachable[0]}")
        required_rows = len(items) if partial else len(items) + len(groups)
        constraints = [LinearConstraint(covered[:required_rows, :], 1, np.inf)]
        if requires:
            constraints.append(prerequisite_rows(tests, requires, variables))
        if partial:
            constraints.append(LinearConstraint(covered[required_rows:, :], 0, np.inf))

            # A group can count only if a selected test witnesses it. Its weight is the number of items it represents.
            weights = np.r_[np.zeros(len(tests)), list(groups.values())]
            constraints.append(LinearConstraint(weights, required, np.inf))
        return cls(len(tests), variables - len(tests), constraints)

    def weigh(self, weights: Collection[float]) -> np.ndarray:
        """Give each test a weight and each indicator none.

        Returns:
            One weight per column.
        """
        return np.r_[list(weights), np.zeros(self.indicators)]

    def keep_size(self, size: int) -> LinearConstraint:
        """Hold the number of tests for the second program.

        Returns:
            One row that asks for exactly `size` tests.
        """
        return LinearConstraint(self.weigh(np.ones(self.tests)), size, size)
