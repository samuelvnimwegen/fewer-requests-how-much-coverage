"""The tests to pick from, and what every way of picking has in common."""

from collections import Counter, defaultdict
from collections.abc import Collection, Hashable, Mapping
from dataclasses import dataclass, field
from typing import ClassVar, Protocol

import numpy as np
from scipy.sparse import csr_array


@dataclass(slots=True)
class TestPool:
    """The tests to pick from, the items each one reaches and the requests each one sends."""

    __test__: ClassVar = False

    items: Mapping[str, Collection[Hashable]]
    requests: Mapping[str, int]
    always: Collection[str] = ()
    tests: list[str] = field(init=False)

    def __post_init__(self) -> None:
        """Sort the tests, so the same pool always gives the same pick."""
        self.tests = sorted(self.items)

    def reached(self, tests: Collection[str]) -> set[Hashable]:
        """Join the items of some tests.

        Returns:
            Every item that one of them reaches.
        """
        return set().union(*(self.items[test] for test in tests))

    def cost(self, tests: Collection[str]) -> int:
        """Add up the requests of some tests.

        Returns:
            The number of requests.
        """
        return sum(self.requests[test] for test in tests)

    def size_of(self, share: float) -> int:
        """Turn a share of the tests into a number. A half rounds up, as in the thesis.

        Returns:
            The number of tests, at least one.
        """
        return max(1, int(share * len(self.tests) + 0.5))

    def reach_matrix(self) -> tuple[csr_array, np.ndarray]:
        """Build one row per group of items that the same tests reach, and count the items in each group.

        Returns:
            The rows and their weights.
        """
        reachers: dict[Hashable, list[int]] = defaultdict(list)
        for column, test in enumerate(self.tests):
            for item in set(self.items[test]):
                reachers[item].append(column)

        # The solver breaks a tie by row order, and the order of a set of texts differs from run to run.
        groups = dict(sorted(Counter(map(tuple, reachers.values())).items()))
        rows = np.repeat(np.arange(len(groups)), [len(group) for group in groups])
        columns = [column for group in groups for column in group]
        matrix = csr_array((np.ones(len(columns)), (rows, columns)), shape=(len(groups), len(self.tests)))
        return matrix, np.array(list(groups.values()), dtype=float)


class Picker(Protocol):
    """One answer to the question which tests stay. A new rule is a new class with this method."""

    def pick(self, pool: TestPool, size: int) -> list[str]:
        """Pick this number of tests, sorted by name."""
        ...
