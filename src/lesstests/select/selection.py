"""Picks the tests of a smaller suite: at random, by coverage at a budget, or as the smallest cover."""

import math
import random
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Protocol

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_array, eye, hstack

from lesstests.coverage.restcov import SuiteCoverage
from lesstests.coverage.traffic import FAMILIES, Item
from lesstests.subject.java import JavaTest


class Ordered(Protocol):
    """A test of any framework. A selector only sorts and hashes it."""

    def __lt__(self, other: Any, /) -> bool:
        """Sort before another test."""
        ...


class Reach(Protocol):
    """The items one test or one target holds, of any kind that sorts and hashes."""

    @property
    def items(self) -> Collection[Any]:
        """The items."""
        ...


class PerTest[T](Protocol):
    """The items of every test."""

    @property
    def per_test(self) -> Mapping[T, Reach]:
        """The items each test reaches."""
        ...


class Witnesses[T](Protocol):
    """The tests that show each traffic item, by family."""

    @property
    def witnesses(self) -> Mapping[str, Mapping[Item, AbstractSet[T]]]:
        """The tests per item."""
        ...


class BudgetTooSmallError(ValueError):
    """The tests or items that must stay need more tests than the budget allows."""


@dataclass(frozen=True, slots=True)
class Budget:
    """The share of tests a smaller suite keeps, like 0.75 for 75 percent."""

    share: float

    def __post_init__(self) -> None:
        """Check the share.

        Raises:
            ValueError: If the share is not above 0 and at most 1. This also catches nan and inf.
        """
        if not 0 < self.share <= 1:
            raise ValueError(f"A budget keeps more than 0% and at most 100% of the tests, not {self.share * 100}%")

    def pick(
        self,
        matrix: "CoverageMatrix[JavaTest]",
        coverage: SuiteCoverage,
        requests: dict[JavaTest, int],
        select: Callable[[int], list[JavaTest]] | None = None,
    ) -> list[JavaTest]:
        """Pick the suite at this share of the eligible pool.

        Returns:
            The Selected tests.
        """
        size = self.size(len(matrix.tests))
        return select(size) if select else CoverageSelector().select(matrix, size)

    def size(self, tests: int) -> int:
        """Turn the share into a number of tests, rounding halves up and keeping at least one.

        Returns:
            The number of tests to keep.
        """
        # Float maths can leave an exact half just under .5, like 0.29 * 50 = 14.499999999999998.
        return max(1, math.floor(round(self.share * tests, 9) + 0.5))

    @property
    def label(self) -> str:
        """The share as a percentage, like `75%` or `12.5%`."""
        return f"{self.share * 100:g}%"


class CoverBudget:
    """Keep the smallest suite that covers every item in the eligible pool."""

    label = "cover"
    share: Literal["cover"] = "cover"

    def pick(
        self, matrix: "CoverageMatrix[JavaTest]", coverage: SuiteCoverage, requests: dict[JavaTest, int]
    ) -> list[JavaTest]:
        """Cover the items the eligible tests can reach.

        Returns:
            The smallest cover, breaking ties by the fewest requests.
        """
        candidates = {test: coverage.per_test[test] for test in matrix.tests}
        return SmallestCover().select(
            candidates, requests, coverage.of(matrix.tests), matrix.traffic, requires=matrix.requires
        )


class PoolTraffic[T](Protocol):
    """Traffic that can be restricted to the eligible tests."""

    def within(self, tests: Iterable[T]) -> Witnesses[T]:
        """Keep only items witnessed by this pool.

        Returns:
            The items and their witnesses in the pool.
        """
        ...


class CoverageMatrix[T: Ordered]:
    """Which tests reach which coverage items, plus the requests each test sends."""

    def __init__(
        self,
        coverage: PerTest[T],
        requests: Mapping[T, int],
        tests: Iterable[T],
        traffic: PoolTraffic[T] | None = None,
        requires: Collection[tuple[T, T]] = (),
    ) -> None:
        """Build the matrix over the given tests. Items no test reaches are left out.

        With `traffic`, every traffic item that one of the tests shows is one more item, after the RESTCov items.
        """
        self.tests: list[T] = sorted(tests)
        self.requires = requires
        self.requests = [requests[test] for test in self.tests]
        reached = sorted({item for test in self.tests for item in coverage.per_test[test].items})
        self.traffic = traffic.within(self.tests) if traffic is not None else None
        families = self.traffic.witnesses if self.traffic is not None else {}
        shown = sorted((name, *item) for name, items in families.items() for item in items)
        self.items: list[Any] = [*reached, *shown]
        index = {item: number for number, item in enumerate(self.items)}
        self.reaches = [sorted(index[item] for item in coverage.per_test[test].items) for test in self.tests]
        if not shown:
            return
        rows = dict(zip(self.tests, self.reaches, strict=True))

        # The traffic items come in rising order, so every row stays sorted.
        for name, *item in shown:
            for test in families[name][tuple(item)]:
                rows[test].append(index[name, *item])


class RandomSelector:
    """Picks tests at random. One instance gives one draw, so a study makes one per draw with its own seed."""

    name = "random"

    def __init__(self, seed: int) -> None:
        """Seed the draw."""
        self._random = random.Random(seed)

    def select(self, matrix: CoverageMatrix[JavaTest], size: int) -> list[JavaTest]:
        """Pick tests at random.

        Returns:
            The picked tests, sorted.
        """
        return self.draw(matrix.tests, size)

    def draw(self, pool: list[JavaTest], size: int) -> list[JavaTest]:
        """Sample from the ordered pool.

        Returns:
            The picked tests, sorted.
        """
        return sorted(self._random.sample(pool, min(size, len(pool))))

    @staticmethod
    def seed_for(base: int, budget: Budget | CoverBudget, draw: int) -> int:
        """Give every budget and draw its own seed, so adding a budget leaves the other draws unchanged.

        Returns:
            The seed.
        """
        key = -1 if budget.share == "cover" else round(budget.share * 1000)
        return base * 1_000_003 + key * 1_009 + draw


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


class CoverageSelector:
    """The Select step. An integer program keeps the most coverage items, then the fewest requests among those.

    It solves two programs. The first finds the most items any group of that size can reach. The second keeps
    that many items and asks for the fewest requests. A tie left after both is broken by the solver.
    """

    name = "selected"

    def select[T: Ordered](
        self,
        matrix: CoverageMatrix[T],
        size: int,
        *,
        required: frozenset[Item] = frozenset(),
        seconds: float | None = None,
    ) -> list[T]:
        """Pick the tests while keeping every required item.

        Returns:
            The picked tests, sorted.

        Raises:
            ValueError: If the pool cannot cover the required items.
            BudgetTooSmallError: If the required items cannot fit this budget.
            RuntimeError: If the solver finds no plan.
        """
        size = min(size, len(matrix.tests))
        if required and not required.issubset(matrix.items):
            raise ValueError("The pool cannot cover the required items.")
        if not matrix.items and not matrix.requires:
            ranked = sorted(zip(matrix.requests, matrix.tests, strict=True))
            return sorted(test for _, test in ranked[:size])
        tests, items = len(matrix.tests), len(matrix.items)
        constraints = self._constraints(matrix, size)
        if matrix.requires:
            constraints.append(prerequisite_rows(matrix.tests, matrix.requires, tests + items))
        integrality = np.concatenate([np.ones(tests), np.zeros(items)])
        bounds = Bounds(0, 1)
        if required:
            bounds = Bounds(np.r_[np.zeros(tests), [item in required for item in matrix.items]], 1)

        options = {"mip_rel_gap": 0.0}
        if seconds is not None:
            options["time_limit"] = seconds
        most_items = np.concatenate([np.zeros(tests), -np.ones(items)])
        first = milp(most_items, constraints=constraints, integrality=integrality, bounds=bounds, options=options)
        if not first.success:
            if required and first.status == 2:
                raise BudgetTooSmallError(
                    f"Cannot keep all required items in {size} tests. Use a larger budget or cover."
                )
            if seconds is not None and getattr(first, "status", None) == 1:
                raise RuntimeError("The solver ran out of time proving budget coverage. Allow more solver time.")
            raise RuntimeError(f"The coverage program failed: {first.message}")
        reachable = round(-first.fun)

        keep_items = LinearConstraint(
            np.concatenate([np.zeros(tests), np.ones(items)]).reshape(1, -1), reachable, np.inf
        )
        fewest_requests = np.concatenate([np.asarray(matrix.requests, dtype=float), np.zeros(items)])
        second = milp(
            fewest_requests,
            constraints=[*constraints, keep_items],
            integrality=integrality,
            bounds=bounds,
            options=options,
        )
        if not second.success:
            if seconds is not None and getattr(second, "status", None) == 1:
                raise RuntimeError("The solver ran out of time proving budget cost. Allow more solver time.")
            raise RuntimeError(f"The request program failed: {second.message}")
        return sorted(test for test, chosen in zip(matrix.tests, second.x[:tests], strict=True) if chosen > 0.5)

    @staticmethod
    def _constraints[T: Ordered](matrix: CoverageMatrix[T], size: int) -> list[LinearConstraint]:
        """Item i counts only when a picked test reaches it, and exactly `size` tests are picked.

        Returns:
            The two constraint blocks.
        """
        tests, items = len(matrix.tests), len(matrix.items)
        rows = [item for reached in matrix.reaches for item in reached]
        columns = np.repeat(np.arange(tests), [len(reached) for reached in matrix.reaches])
        reach = csr_array((np.ones(len(rows)), (rows, columns)), shape=(items, tests))
        reach.data.fill(1)
        count = np.concatenate([np.ones(tests), np.zeros(items)]).reshape(1, -1)
        return [CoverageSelector.reach_constraint(reach), LinearConstraint(count, size, size)]

    @staticmethod
    def reach_constraint(incidence: csr_array) -> LinearConstraint:
        """Count an item only if a chosen test reaches it.

        Returns:
            One constraint per row of the item by test matrix.
        """
        assert incidence.shape is not None
        rows = hstack([-incidence, eye(incidence.shape[0])], format="csr")
        return LinearConstraint(rows, -np.inf, 0)


@dataclass(frozen=True, slots=True)
class CoverOptions:
    """Traffic families and the minimum share of their combined items."""

    families: tuple[str, ...] = ()
    share: float = 1.0

    def __post_init__(self) -> None:
        """Check the cover settings.

        Raises:
            ValueError: If a family is unknown or the share is outside the unit interval.
        """
        unknown = set(self.families).difference(FAMILIES)
        if unknown:
            raise ValueError(f"Unknown traffic families: {', '.join(sorted(unknown))}")
        if not 0 <= self.share <= 1:
            raise ValueError("Traffic share must be between 0 and 1")


class CoverTimeoutError(RuntimeError):
    """The solver ran out of time without finding a cover."""


@dataclass(frozen=True, slots=True)
class CoverSolution[T]:
    """A cover with a lower bound when the solver timed out before finishing both objectives."""

    tests: list[T]
    lower_bound: int | None = None


class SmallestCover:
    """Picks the fewest tests that still reach every item of a target, then the fewest requests among those.

    The first program finds the smallest size. The second keeps that size and asks for the fewest requests.
    """

    def select[T: Ordered](
        self,
        candidates: Mapping[T, Reach],
        requests: Mapping[T, int],
        target: Reach,
        traffic: Witnesses[T] | None = None,
        share: float = 1.0,
        requires: Collection[tuple[T, T]] = (),
    ) -> list[T]:
        """Pick the tests.

        Returns:
            The picked tests, sorted.
        """
        return self.solve(candidates, requests, target, traffic, share, requires=requires).tests

    def solve[T: Ordered](
        self,
        candidates: Mapping[T, Reach],
        requests: Mapping[T, int],
        target: Reach,
        traffic: Witnesses[T] | None = None,
        share: float = 1.0,
        *,
        requires: Collection[tuple[T, T]] = (),
        seconds: float | None = None,
    ) -> CoverSolution[T]:
        """Run both programs with an optional time limit per program.

        Returns:
            The chosen tests and a bound if time ran out.

        Raises:
            ValueError: If the required coverage is impossible or the share is invalid.
            CoverTimeoutError: If no cover was found in time.
            RuntimeError: If the solver fails.
        """
        if not 0 <= share <= 1:
            raise ValueError("Traffic share must be between 0 and 1")
        tests = sorted(candidates)
        items = sorted(target.items)

        # Items with the same witnesses count together even when only part of the traffic is required.
        groups: Counter[frozenset[T]] = Counter()
        if traffic is not None and share > 0:
            groups.update(
                frozenset(family[item] & candidates.keys())
                for family in traffic.witnesses.values()
                for item in sorted(family)
            )
        if not items and not groups:
            return CoverSolution([])

        # Decimal multiplication keeps a share such as 0.14 from rounding just above seven of fifty.
        required = math.ceil(Decimal(str(share)) * groups.total())
        if groups.total() - groups[frozenset()] < required:
            raise ValueError("The eligible tests cannot cover the required traffic share")
        partial = 0 < required < groups.total()
        variables = len(tests) + (len(groups) if partial else 0)
        index = {item: number for number, item in enumerate(items)}
        rows: list[int] = []
        cols: list[int] = []
        for column, test in enumerate(tests):
            for item in candidates[test].items:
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
        indicators = np.zeros(variables - len(tests))
        count = np.r_[np.ones(len(tests)), indicators]
        bounds = Bounds(0, 1)
        options = {"mip_rel_gap": 0.0}
        if seconds is not None:
            options["time_limit"] = seconds

        def chosen(values: Any) -> list[T]:
            return [test for test, keep in zip(tests, values[: len(tests)], strict=True) if keep > 0.5]

        # The group indicators are whole numbers too. A fraction inside the solver's tolerance would count as an item.
        whole = np.ones(variables)
        fewest_tests = milp(count, constraints=constraints, integrality=whole, bounds=bounds, options=options)
        if not fewest_tests.success:
            if seconds is not None and getattr(fewest_tests, "status", None) == 1:
                if fewest_tests.x is None:
                    raise CoverTimeoutError("The solver reached its time limit with no cover. Allow more solver time.")
                bound = getattr(fewest_tests, "mip_dual_bound", None)
                # The bound can sit a rounding error above an integer. Never round that integer up.
                minimum = max(1, math.ceil(bound - 1e-6)) if bound is not None and math.isfinite(bound) else 1
                return CoverSolution(chosen(fewest_tests.x), minimum)
            if getattr(fewest_tests, "status", None) == 2:
                raise RuntimeError("The cover program is infeasible. Check the target items and eligible tests.")
            raise RuntimeError(f"The cover program failed: {fewest_tests.message}")
        size = round(fewest_tests.fun)
        constraints.append(LinearConstraint(count, size, size))
        cost = np.r_[[requests[test] for test in tests], indicators]
        cheapest = milp(cost, constraints=constraints, integrality=whole, bounds=bounds, options=options)
        if not cheapest.success:
            if seconds is not None and getattr(cheapest, "status", None) == 1:
                values = cheapest.x if cheapest.x is not None else fewest_tests.x
                kept = chosen(values)
                # The count is proven. No cover of that size can beat the cheapest test in every place.
                floor = size * min(requests[test] for test in tests)
                first = chosen(fewest_tests.x)
                if all(len(pick) == size and sum(requests[t] for t in pick) == floor for pick in (first, kept)):
                    return CoverSolution(kept)
                return CoverSolution(kept, size)
            raise RuntimeError(f"The request program failed: {cheapest.message}")
        return CoverSolution(chosen(cheapest.x))
