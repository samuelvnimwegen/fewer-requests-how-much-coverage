import math
import random
from collections.abc import Sequence

from lesstests.picking.repair import PickRepair


class DependentSuite:
    """Tests that each pass only after the earlier tests they need have passed."""

    def __init__(self, seed: int) -> None:
        draw = random.Random(seed)
        self.order = [f"t{number}" for number in range(draw.randint(1, 60))]
        self.needs = {
            test: set(draw.sample(self.order[:number], min(number, draw.choice([0, 0, 0, 1, 2]))))
            for number, test in enumerate(self.order)
        }
        self.broken = {test for test in self.order if draw.random() < 0.05}
        self.kept = draw.sample(self.order, draw.randint(0, min(6, len(self.order))))

    def red(self, tests: Sequence[str]) -> list[str]:
        assert list(tests) == [test for test in self.order if test in tests]
        passed: set[str] = set()
        for test in tests:
            passed |= {test} if test not in self.broken and self.needs[test] <= passed else set()
        return [test for test in tests if test not in passed]

    def closure(self, tests: set[str]) -> set[str]:
        """The tests with everything they need, which is the only smallest repair."""
        grown = tests.union(*(self.needs[test] for test in tests))
        return grown if grown == tests else self.closure(grown)


def test_a_repair_adds_exactly_the_needed_tests_in_few_runs() -> None:
    for seed in range(400):
        suite = DependentSuite(seed)
        hopeless = {test for test in suite.kept if suite.closure({test}) & suite.broken}
        repair = PickRepair(suite.order, suite.red)
        repaired = repair.repair(suite.kept)

        assert set(repaired) == set(suite.kept) | suite.closure(set(suite.kept) - hopeless), seed
        assert suite.red(repaired) == [test for test in suite.order if test in hopeless], seed
        assert set(repair.unrepaired) == hopeless, seed
        added = len(repaired) - len(set(suite.kept))
        assert repair.runs <= 1 + len(suite.kept) + added * (math.ceil(math.log2(len(suite.order) + 1)) + 2), seed
