"""Compare the Reduce choices with all subsets of small synthetic pools."""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from unittest.mock import patch

import numpy as np
import pytest
from scipy.optimize import OptimizeResult

from lesstests.select.selection import CoverageMatrix, CoverageSelector, SmallestCover


@dataclass(frozen=True, slots=True)
class CoveredItems:
    """The ordinary coverage items reached by one test or required by a target."""

    items: frozenset[str]


@dataclass(frozen=True, slots=True)
class Traffic:
    """The test names witnessing each traffic item within its family."""

    witnesses: dict[str, dict[tuple[str, ...], set[str]]]


@dataclass(frozen=True, slots=True)
class Outcome:
    """The selected names, their item union and their request total."""

    tests: tuple[str, ...]
    items: frozenset[str]
    requests: int


class Pool:
    """Synthetic test coverage and request counts for both selectors."""

    def __init__(self, **tests: tuple[str, int]) -> None:
        """Take each test as its item letters and its request count."""
        self.per_test = {name: CoveredItems(frozenset(items)) for name, (items, _) in tests.items()}
        self.requests = {name: count for name, (_, count) in tests.items()}

    def outcome(self, tests: tuple[str, ...]) -> Outcome:
        """Measure a subset from the synthetic records.

        Returns:
            Its sorted names, union of ordinary items and total requests.
        """
        items = frozenset(item for test in tests for item in self.per_test[test].items)
        return Outcome(tuple(sorted(tests)), items, sum(self.requests[test] for test in tests))

    def subsets(self) -> Iterator[Outcome]:
        """Enumerate all subsets without using the selectors.

        Yields:
            Outcomes from the empty subset through the full pool.
        """
        for size in range(len(self.per_test) + 1):
            for tests in combinations(self.per_test, size):
                yield self.outcome(tests)

    def optima(self, rank: Callable[[Outcome], tuple[int, int]], feasible: Callable[[Outcome], bool]) -> list[Outcome]:
        """Rank the feasible outcomes.

        Returns:
            Every outcome with the lowest rank.
        """
        ranked = [(rank(choice), choice) for choice in self.subsets() if feasible(choice)]
        best = min(score for score, _ in ranked)
        return [choice for score, choice in ranked if score == best]


EMPTY_ITEMS = Pool(costly=("", 3), first=("", 1), second=("", 1))
DISTINCT_UNIONS = Pool(left=("ax", 1), right=("ay", 1), narrow=("a", 4))
TRADEOFF = Pool(wide=("ab", 7), left=("a", 1), right=("b", 1))
DUPLICATES = Pool(alpha=("ab", 6), beta=("ab", 4), gamma=("ab", 4), delta=("c", 1), blank=("", 0))
TRAFFIC = Traffic({"commands": {("x",): {"alpha"}, ("y",): {"alpha"}}, "fields": {("z",): {"blank"}}})
ROUNDING = Pool(cheap=("a", 1), expensive=("a", 9))
ROUNDING_TRAFFIC = Traffic({"fields": {(str(i),): {"cheap" if i < 7 else "expensive"} for i in range(50)}})


class TestReduceObjectives:
    """Check each selector against the optima among feasible subsets."""

    @pytest.mark.parametrize(
        ("pool", "budget"),
        [
            pytest.param(EMPTY_ITEMS, 1, id="empty_items_tie"),
            pytest.param(EMPTY_ITEMS, 2, id="empty_items_cost"),
            pytest.param(DISTINCT_UNIONS, 1, id="distinct_unions_tie"),
            pytest.param(TRADEOFF, 1, id="coverage_before_cost"),
            pytest.param(TRADEOFF, 2, id="cost_after_coverage"),
            pytest.param(TRADEOFF, 4, id="budget_above_pool_size"),
            pytest.param(DUPLICATES, 1, id="below_full_cover"),
            pytest.param(DUPLICATES, 2, id="full_cover_with_ties"),
            pytest.param(DUPLICATES, 3, id="exact_budget_includes_blank"),
        ],
    )
    def test_select_at_budget(self, pool: Pool, budget: int) -> None:
        """Check exact size, maximum item count and minimum requests."""
        size = min(budget, len(pool.per_test))
        optima = pool.optima(
            lambda choice: (-len(choice.items), choice.requests),
            lambda choice: len(choice.tests) == size,
        )

        matrix = CoverageMatrix(pool, pool.requests, pool.per_test)
        actual = pool.outcome(tuple(CoverageSelector().select(matrix, budget)))
        assert actual in optima, f"Picked {actual!r}. Optimal outcomes are {optima!r}."

    @pytest.mark.parametrize(
        ("pool", "target", "traffic", "share"),
        [
            pytest.param(EMPTY_ITEMS, "", None, 1, id="empty_target"),
            pytest.param(DISTINCT_UNIONS, "axy", None, 1, id="full_target"),
            pytest.param(DISTINCT_UNIONS, "a", None, 1, id="target_only_with_ties"),
            pytest.param(TRADEOFF, "ab", None, 1, id="size_before_cost"),
            pytest.param(DUPLICATES, "abc", None, 1, id="cost_after_size"),
            pytest.param(DUPLICATES, "abc", TRAFFIC, 0, id="zero_traffic"),
            pytest.param(DUPLICATES, "abc", TRAFFIC, 0.5, id="partial_traffic"),
            pytest.param(DUPLICATES, "abc", TRAFFIC, 0.67, id="rounded_traffic"),
            pytest.param(DUPLICATES, "abc", TRAFFIC, 1, id="full_traffic"),
            pytest.param(ROUNDING, "a", ROUNDING_TRAFFIC, 0.14, id="exact_decimal_traffic"),
        ],
    )
    def test_smallest_cover(self, pool: Pool, target: str, traffic: Traffic | None, share: float) -> None:
        """Check target coverage, traffic coverage, minimum size and minimum requests."""
        target_items = frozenset(target)
        witnesses = [tests for family in traffic.witnesses.values() for tests in family.values()] if traffic else []
        required = math.ceil(Fraction(str(share)) * len(witnesses))

        def feasible(choice: Outcome) -> bool:
            """Check if the choice reaches both coverage targets.

            Returns:
                Whether the choice covers the target items and enough traffic items.
            """
            reached = sum(not tests.isdisjoint(choice.tests) for tests in witnesses)
            return target_items <= choice.items and reached >= required

        optima = pool.optima(lambda choice: (len(choice.tests), choice.requests), feasible)
        chosen = SmallestCover().select(pool.per_test, pool.requests, CoveredItems(target_items), traffic, share)
        actual = pool.outcome(tuple(chosen))
        assert actual in optima, f"Picked {actual!r}. Optimal outcomes are {optima!r}."


class TestReduceGuards:
    """Reject invalid inputs and failed optimisation results."""

    @pytest.mark.parametrize("share", [-0.5, 1.5], ids=["below_zero", "above_one"])
    def test_smallest_cover_rejects_invalid_share(self, share: float) -> None:
        """Require a share from zero to one even without a traffic target."""
        pool = TRADEOFF
        with pytest.raises(ValueError, match="^Traffic share must be between 0 and 1$"):
            SmallestCover().select(pool.per_test, pool.requests, CoveredItems(frozenset("ab")), share=share)

    @staticmethod
    def _solver_results(failed_stage: int, first_value: int, solution: list[int]) -> list[OptimizeResult]:
        """Supply a feasible incumbent even when the solver reaches its time limit."""
        results = [
            OptimizeResult(success=True, fun=value, x=np.array(solution))
            for value in (first_value, TRADEOFF.requests["wide"])
        ]
        failed = results[failed_stage - 1]
        failed.success = False
        failed.message = "Time limit reached"
        return results

    @pytest.mark.parametrize(("stage", "program"), [(1, "coverage"), (2, "request")], ids=["coverage", "requests"])
    def test_coverage_selector_rejects_failed_solve(self, stage: int, program: str) -> None:
        """Report which program failed and stop there."""
        pool = TRADEOFF
        matrix = CoverageMatrix(pool, pool.requests, pool.per_test)
        results = self._solver_results(stage, -2, [0, 0, 1, 1, 1])
        with (
            patch("lesstests.select.selection.milp", side_effect=results) as solve,
            pytest.raises(RuntimeError, match=f"^The {program} program failed: Time limit reached$"),
        ):
            CoverageSelector().select(matrix, 1)
        assert solve.call_count == stage

    @pytest.mark.parametrize(("stage", "program"), [(1, "cover"), (2, "request")], ids=["cover", "requests"])
    def test_smallest_cover_rejects_failed_solve(self, stage: int, program: str) -> None:
        """Report which program failed and stop there."""
        pool = TRADEOFF
        results = self._solver_results(stage, 1, [0, 0, 1])
        with (
            patch("lesstests.select.selection.milp", side_effect=results) as solve,
            pytest.raises(RuntimeError, match=f"^The {program} program failed: Time limit reached$"),
        ):
            SmallestCover().select(pool.per_test, pool.requests, CoveredItems(frozenset("ab")))
        assert solve.call_count == stage
