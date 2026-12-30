import random
from itertools import combinations

from lesstests.picking.baselines import FastPlusPlusPicker, GreedyPicker, RandomPicker
from lesstests.picking.exact_solver import ExactSolver
from lesstests.picking.pool import TestPool


class SmallPool:
    """A random pool that is small enough to try every subset."""

    def __init__(self, seed: int) -> None:
        self.draw = random.Random(seed)
        names = [f"t{number}" for number in range(self.draw.randint(1, 8))]
        facts = range(self.draw.randint(0, 12))
        self.pool = TestPool(
            {name: frozenset(fact for fact in facts if self.draw.random() < 0.3) for name in names},
            {name: self.draw.randint(0, 5) for name in names},
            self.draw.sample(names, self.draw.randint(0, min(2, len(names)))),
        )

    def score(self, tests: tuple[str, ...] | list[str]) -> tuple[int, int]:
        """Lower is better: most items first, then fewest requests."""
        return -len(self.pool.reached(tests)), self.pool.cost(tests)

    def best(self, size: int) -> tuple[int, int]:
        always = set(self.pool.always)
        return min(self.score(tests) for tests in combinations(self.pool.tests, size) if always <= set(tests))


def test_the_solver_is_as_good_as_trying_every_subset() -> None:
    for seed in range(200):
        small, solver = SmallPool(seed), ExactSolver()
        pool, sizes = small.pool, range(len(small.pool.always), len(small.pool.tests) + 1)
        smallest = next(size for size in sizes if -small.best(size)[0] == len(pool.reached(pool.tests)))
        some = small.draw.choice(sizes)
        for pick, size in ((solver.smallest_cover(pool), smallest), (solver.pick(pool, some), some)):
            assert set(pool.always) <= set(pick) and len(pick) == size, seed
            assert small.score(pick) == small.best(size), seed


def test_a_baseline_picks_the_asked_number_and_repeats_itself() -> None:
    texts = {f"t{number}": f"text {number % 3}" for number in range(8)}
    for seed in range(50):
        pool = SmallPool(seed).pool
        for picker in (RandomPicker(seed), GreedyPicker(), FastPlusPlusPicker(texts, seed)):
            for size in range(1, len(pool.tests) + 1):
                pick = picker.pick(pool, size)
                assert len(set(pick)) == size and set(pick) <= set(pool.tests)
                assert pick == picker.pick(pool, size) == sorted(pick)


def test_greedy_takes_the_most_new_items_and_starts_over_when_none_are_left() -> None:
    pool = TestPool({"a": [1, 2, 3], "b": [3, 4], "c": [1, 2], "d": [4]}, {"a": 1, "b": 2, "c": 1, "d": 1})
    assert [GreedyPicker().pick(pool, size) for size in (1, 2, 3)] == [["a"], ["a", "d"], ["a", "c", "d"]]


def test_the_names_of_the_items_do_not_change_the_pick() -> None:
    for seed in range(15):
        draw = random.Random(seed)
        items = {f"t{number:02}": [fact for fact in range(30) if draw.random() < 0.15] for number in range(20)}
        renamed = {test: [-fact for fact in facts] for test, facts in items.items()}
        first, second = (ExactSolver().pick(TestPool(named, dict.fromkeys(items, 1)), 5) for named in (items, renamed))
        assert first == second, seed
