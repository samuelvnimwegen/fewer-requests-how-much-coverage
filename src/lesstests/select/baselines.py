"""The suites Selected is compared with: Random, Greedy, FAST++ and the tied picks."""

import math
import random
import re
from collections import Counter, defaultdict
from collections.abc import Container, Iterator, Sequence
from dataclasses import dataclass
from itertools import islice
from typing import Protocol, Self

import numpy as np
from numpy.typing import NDArray
from scipy.sparse import csr_array

from lesstests.api_traffic.request_response import Exchange
from lesstests.coverage.restcov import CoverageItem, Criterion
from lesstests.record.recording_storage import Recording
from lesstests.select.selection import CoverageMatrix, RandomSelector
from lesstests.select.tied import TiedPicks
from lesstests.subject.java import JavaSuite, JavaTest


class Baseline(Protocol):
    """Pick a comparison suite for one Selected suite and draw."""

    name: str

    # A baseline that gives the same suite for every seed is drawn once.
    seeded: bool

    def draw(self, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int) -> list[JavaTest]:
        """Pick from the same pool as Selected.

        Returns:
            The comparison suite.
        """
        ...


class UniformRandom:
    """Give every suite of the same size an equal chance."""

    name = "random"
    seeded = True

    def draw(self, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int) -> list[JavaTest]:
        """Sample without replacement.

        Returns:
            A suite with as many tests as Selected.
        """
        return RandomSelector(seed).select(matrix, len(selected))


class LengthMatchedRandom:
    """Sample within groups of tests that send exactly the same number of requests."""

    name = "length-matched-random"
    seeded = True

    def draw(self, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int) -> list[JavaTest]:
        """Match the number of tests Selected picked at each length.

        Returns:
            A suite with the same test lengths as Selected.
        """
        picked = set(selected)
        groups: dict[int, list[JavaTest]] = defaultdict(list)
        counts: Counter[int] = Counter()
        for test, length in zip(matrix.tests, matrix.requests, strict=True):
            groups[length].append(test)
            if test in picked:
                counts[length] += 1
        rng = random.Random(seed)
        return sorted(test for length, count in counts.items() for test in rng.sample(groups[length], count))


class Greedy:
    """Keep adding the test that reaches the most RESTCov items not reached yet.

    A tie goes to the test with the fewest requests, then to the lower test id.
    """

    name = "greedy"
    seeded = False

    def draw(self, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int) -> list[JavaTest]:
        """Pick as many tests as Selected. The seed changes nothing.

        Returns:
            The greedy suite, sorted.
        """
        return sorted(self.order(matrix, len(selected)))

    def order(self, matrix: CoverageMatrix[JavaTest], size: int) -> list[JavaTest]:
        """Take tests until the size is reached.

        When no test adds an item, the reached items are forgotten and the rule goes on over the tests left.

        Returns:
            The tests in the order they were taken.
        """
        return list(islice(self._steps(matrix, self._wanted(matrix, frozenset(Criterion.restcov())), again=True), size))

    def cover(self, matrix: CoverageMatrix[JavaTest], criteria: Container[Criterion]) -> list[JavaTest]:
        """Take tests until every item of the given criteria that the pool reaches is reached.

        Returns:
            The greedy cover, sorted.
        """
        return sorted(self._steps(matrix, self._wanted(matrix, criteria), again=False))

    @staticmethod
    def _wanted(matrix: CoverageMatrix[JavaTest], criteria: Container[Criterion]) -> frozenset[int]:
        """Number the RESTCov items of the criteria. Any other kind of item in the matrix never counts.

        Returns:
            The item numbers.
        """
        return frozenset(
            number
            for number, item in enumerate(matrix.items)
            if isinstance(item, CoverageItem) and item.criterion in criteria
        )

    @staticmethod
    def _steps(matrix: CoverageMatrix[JavaTest], wanted: frozenset[int], again: bool) -> Iterator[JavaTest]:
        """Take one test per step. Without `again` the steps end when no test adds a wanted item.

        Yields:
            The next test.
        """
        left = {number: wanted.intersection(reached) for number, reached in enumerate(matrix.reaches)}
        reached: set[int] = set()
        while left:
            gains = {number: len(items - reached) for number, items in left.items()}
            if not any(gains.values()):
                if not again:
                    return
                if reached:
                    reached = set()
                    continue
            best = min(left, key=lambda n: (-gains[n], matrix.requests[n], matrix.tests[n].id))
            reached |= left.pop(best)
            yield matrix.tests[best]


@dataclass(frozen=True, slots=True)
class SuiteTexts:
    """One text per test for FAST++, and what kind of text it is."""

    CODE = "test code"
    REQUESTS = "recorded requests"

    kind: str
    texts: dict[JavaTest, str]

    @classmethod
    def of(cls, recording: Recording) -> Self:
        """Read the method text of every recorded test from the project copy of the recording.

        When one method is missing, every test gets the text of its recorded requests, so all vectors are of one kind.

        Returns:
            The texts.
        """
        records = recording.records_for_coverage()
        try:
            found = JavaSuite(recording.project_folder, recording.meta()["package"]).sources()
        except (OSError, ValueError, KeyError):
            found = {}
        if all(record.test in found for record in records):
            return cls(cls.CODE, {record.test: found[record.test] for record in records})
        return cls(cls.REQUESTS, {record.test: "\n".join(map(cls._request, record.exchanges)) for record in records})

    @staticmethod
    def _request(exchange: Exchange) -> str:
        """Write the method, the path with its query and the body of one request.

        Returns:
            The request as text.
        """
        request = exchange.request
        return f"{request.method} {request.target} {request.body.data.decode(errors='replace')}"


class FastPlusPlus:
    """FAST++ of Cruciani et al. (ICSE 2019): spread the suite over the texts of the tests, with no coverage data.

    The first test is drawn at random. Each next test is drawn with a chance in proportion to its squared distance
    to the nearest test already taken. The distances are exact, without the random projection of the paper.
    """

    name = "fast++"
    seeded = True

    # The words scikit-learn's HashingVectorizer counts, which the public FAST-R code uses.
    _WORD = re.compile(r"\b\w\w+\b")

    def __init__(self, texts: SuiteTexts) -> None:
        """Turn every text into a vector and keep the squared distance between each two."""
        self.texts = texts
        self._rows = {test: number for number, test in enumerate(sorted(texts.texts))}
        self._distances = self._squared_distances([texts.texts[test] for test in self._rows])

    @classmethod
    def _squared_distances(cls, texts: Sequence[str]) -> NDArray[np.float64]:
        """Count the words of each text, scale each row to length 1 and measure every pair.

        Returns:
            The squared Euclidean distances, with exact zeros for equal vectors.
        """
        counts = [Counter(cls._WORD.findall(text.lower())) for text in texts]
        columns = {word: number for number, word in enumerate(sorted(set().union(*counts)))}
        offsets = np.cumsum([0, *map(len, counts)])
        indices = [columns[word] for words in counts for word in words]
        # Proportional word counts should become identical even before floating point normalisation.
        values: list[float] = []
        for words in counts:
            divisor = math.gcd(*words.values()) or 1
            values.extend(count // divisor for count in words.values())
        vectors = csr_array((values, indices, offsets), shape=(len(texts), len(columns)), dtype=float)
        vectors.sort_indices()
        lengths = np.sqrt(vectors.multiply(vectors).sum(axis=1))
        vectors = vectors.multiply(1 / np.where(lengths > 0, lengths, 1)[:, None]).tocsr()
        products = (vectors @ vectors.T).toarray()
        squares = products.diagonal()

        distances = squares[:, None] + squares[None, :] - 2 * products
        # For close rows the subtraction can lose the entire difference. Subtract the coordinates first instead.
        for row in range(len(texts)):
            close = np.flatnonzero(distances[row, :row] < 1e-8)
            if len(close):
                delta = vectors[close] - vectors[[row] * len(close)]
                distances[row, close] = distances[close, row] = delta.multiply(delta).sum(axis=1)
        return distances

    def draw(self, matrix: CoverageMatrix[JavaTest], selected: list[JavaTest], seed: int) -> list[JavaTest]:
        """Pick as many tests as Selected.

        Returns:
            The FAST++ suite, sorted.
        """
        rng = random.Random(seed)
        rows = [self._rows[test] for test in matrix.tests]
        distances = self._distances[np.ix_(rows, rows)]
        size = min(len(selected), len(rows))
        if size == 0:
            return []
        taken = [rng.randrange(len(rows))]
        nearest = distances[taken[0]].copy()
        while len(taken) < size:
            nearest[taken[-1]] = 0
            if not nearest.any():
                # Every test left has the text of a taken one. The public code fills the places at random too.
                rest = sorted(set(range(len(rows))).difference(taken))
                taken += rng.sample(rest, size - len(taken))
                break
            taken += rng.choices(range(len(rows)), weights=nearest.tolist())
            nearest = np.minimum(nearest, distances[taken[-1]])
        return sorted(matrix.tests[number] for number in taken)


DEFAULT_BASELINES: tuple[Baseline, ...] = (UniformRandom(), LengthMatchedRandom())


class BaselineCatalog:
    """Builds baselines by name. FAST++ reads the texts of a recording, so it cannot be made ahead."""

    NAMES = (UniformRandom.name, LengthMatchedRandom.name, Greedy.name, FastPlusPlus.name, TiedPicks.name)

    # The baselines with one pick per budget, which a report shows as plain numbers.
    ONE_PICK = frozenset({Greedy.name})

    @staticmethod
    def build(names: Sequence[str], recording: Recording) -> list[Baseline]:
        """Make each named baseline once, in the order given.

        Returns:
            The baselines.

        Raises:
            ValueError: If a name is unknown.
        """
        ready = (UniformRandom(), LengthMatchedRandom(), Greedy(), TiedPicks())
        simple: dict[str, Baseline] = {baseline.name: baseline for baseline in ready}
        unknown = sorted(set(names).difference(BaselineCatalog.NAMES))
        if unknown:
            raise ValueError(f"Unknown baselines: {', '.join(unknown)}")
        return [
            FastPlusPlus(SuiteTexts.of(recording)) if name == FastPlusPlus.name else simple[name]
            for name in dict.fromkeys(names)
        ]
