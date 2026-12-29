"""Picks fewer tests: the smallest set that keeps every item, or the best set of a given size."""

import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Hashable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, ClassVar

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_array, eye_array, hstack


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


@dataclass(slots=True)
class RandomPicker:
    """Draws tests at random, as a baseline."""

    seed: int = 0

    def pick(self, pool: TestPool, size: int) -> list[str]:
        """Draw without looking at any item.

        Returns:
            The picked tests, sorted.
        """
        return sorted(random.Random(self.seed).sample(pool.tests, size))


class GreedyPicker:
    """Keeps adding the test with the most new items, as a baseline. A tie goes to the fewest requests."""

    def pick(self, pool: TestPool, size: int) -> list[str]:
        """Take one test at a time. When nothing new is left, the reached items are forgotten.

        Returns:
            The picked tests, sorted.
        """
        reach, weights = pool.reach_matrix()
        requests = np.array([pool.requests[test] for test in pool.tests])
        new, taken = weights.copy(), []
        while len(taken) < size:
            gain = new @ reach
            gain[taken] = -1
            best = np.lexsort((requests, -gain))[0]
            if gain[best] == 0 and (new < weights).any():
                new = weights.copy()
                continue
            new[reach[:, [best]].nonzero()[0]] = 0
            taken.append(best)
        return sorted(pool.tests[number] for number in taken)


@dataclass(slots=True)
class FastPlusPlusPicker:
    """FAST++ of Cruciani et al. (ICSE 2019), as a baseline. It spreads the pick over the texts of the tests.

    Each next test is drawn with a chance in proportion to its squared distance to the nearest picked test.
    """

    # The words scikit-learn's HashingVectorizer counts, which the public FAST-R code uses.
    WORD: ClassVar = re.compile(r"\b\w\w+\b")

    texts: Mapping[str, str]
    seed: int = 0

    def pick(self, pool: TestPool, size: int) -> list[str]:
        """Draw tests whose texts lie far apart. No coverage is used.

        Returns:
            The picked tests, sorted.
        """
        vectors, draw = self._vectors(tuple(self.texts[test] for test in pool.tests)), random.Random(self.seed)
        lengths = vectors.multiply(vectors).sum(axis=1)
        taken = [draw.randrange(len(pool.tests))]
        nearest = np.full(len(pool.tests), np.inf)
        while len(taken) < size:
            shared = vectors @ vectors[taken[-1:]].toarray()[0]
            nearest = np.minimum(nearest, lengths + lengths[taken[-1]] - 2 * shared)

            # Two texts with the same words are no distance apart, but the sums leave a tiny rest.
            nearest[nearest < 1e-9] = 0
            if not nearest.any():
                taken += draw.sample(sorted(set(range(len(pool.tests))) - set(taken)), size - len(taken))
                break
            taken += draw.choices(range(len(pool.tests)), weights=nearest.tolist())
        return sorted(pool.tests[number] for number in taken)

    @staticmethod
    @lru_cache(maxsize=1)
    def _vectors(texts: tuple[str, ...]) -> csr_array:
        """Count the words of each text and scale each row to length one.

        Returns:
            One row per text and one column per word.
        """
        counts = [Counter(FastPlusPlusPicker.WORD.findall(text.lower())) for text in texts]
        columns = {word: number for number, word in enumerate(sorted(set().union(*counts)))}
        rows = [row for row, words in enumerate(counts) for _ in words]
        places = [columns[word] for words in counts for word in words]
        lengths = [math.hypot(*words.values()) for words in counts]
        values = [count / lengths[row] for row, words in enumerate(counts) for count in words.values()]
        return csr_array((values, (rows, places)), shape=(len(counts), max(1, len(columns))))
