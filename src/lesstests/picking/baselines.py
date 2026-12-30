"""Simpler ways to pick, to compare the exact pick with."""

import math
import random
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import ClassVar

import numpy as np
from scipy.sparse import csr_array

from lesstests.picking.pool import TestPool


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
