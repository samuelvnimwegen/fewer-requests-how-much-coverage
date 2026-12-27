import inspect
from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest
from scipy.optimize import OptimizeResult, milp

from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.select.selection import CoverageMatrix, CoverageSelector, SmallestCover
from lesstests.select.solver_results import CoverSolution, CoverTimeoutError
from lesstests.subject.java import JavaTest

A, B, C = (JavaTest("suite.Api", name) for name in "abc")
PER_TEST = {
    test: CoverageSet(CoverageItem(Criterion.STATUS, key) for key in keys)
    for test, keys in {A: "x", B: "y", C: "xy"}.items()
}
FULL = CoverageSet.union(PER_TEST.values())
REQUESTS = {A: 1, B: 1, C: 3}
MATRIX = CoverageMatrix(SuiteCoverage(PER_TEST, FULL, {}), REQUESTS, PER_TEST)
EXACT = {"mip_rel_gap": 0.0}


def _cover(**limit: Any) -> CoverSolution[JavaTest]:
    return SmallestCover().solve(PER_TEST, REQUESTS, FULL, **limit)


def _budget(**limit: Any) -> list[JavaTest]:
    return CoverageSelector().select(MATRIX, 1, **limit)


def _stopped(chosen: list[int] | None = None, bound: float | None = None) -> OptimizeResult:
    x = None if chosen is None else np.array(chosen)
    return OptimizeResult(success=False, status=1, message="Time limit reached", x=x, mip_dual_bound=bound)


def _solved(value: int, chosen: list[int]) -> OptimizeResult:
    return OptimizeResult(success=True, status=0, fun=value, x=np.array(chosen))


@pytest.mark.parametrize("solve", [_cover, _budget], ids=["cover", "budget"])
def test_the_solver_is_exact_and_unlimited_unless_one_call_asks_for_a_limit(solve: Callable[..., Any]) -> None:
    with patch("lesstests.select.selection.milp", side_effect=milp) as program:
        solve()
        solve(seconds=60)
        solve()
    options = [call.kwargs["options"] for call in program.call_args_list]
    limited = EXACT | {"time_limit": 60}
    assert options == [EXACT, EXACT, limited, limited, EXACT, EXACT]


def test_the_default_time_limit_is_none() -> None:
    for method in (SmallestCover.solve, CoverageSelector.select):
        assert inspect.signature(method).parameters["seconds"].default is None


def test_a_finished_cover_has_no_bound_with_or_without_a_limit() -> None:
    assert _cover() == _cover(seconds=60) == CoverSolution([C], None)


def test_an_unproven_cover_carries_its_lower_bound() -> None:
    with patch("lesstests.select.selection.milp", return_value=_stopped([1, 1, 0], 1.0000000000000002)):
        assert _cover(seconds=1) == CoverSolution([A, B], 1)


def test_a_cover_with_an_unproven_request_count_keeps_the_proven_size_as_its_bound() -> None:
    with patch("lesstests.select.selection.milp", side_effect=[_solved(1, [0, 0, 1]), _stopped()]):
        assert _cover(seconds=1) == CoverSolution([C], 1)


def test_a_timeout_without_a_cover_is_an_error() -> None:
    with (
        patch("lesstests.select.selection.milp", return_value=_stopped()),
        pytest.raises(CoverTimeoutError, match="no cover"),
    ):
        _cover(seconds=1)


@pytest.mark.parametrize(("done", "reason"), [([], "coverage"), ([_solved(-2, [0, 0, 1, 1, 1])], "cost")])
def test_a_budget_timeout_is_an_error_even_with_a_feasible_pick(done: list[OptimizeResult], reason: str) -> None:
    results = [*done, _stopped([0, 0, 1, 1, 1])]
    with (
        patch("lesstests.select.selection.milp", side_effect=results) as program,
        pytest.raises(RuntimeError, match=f"ran out of time proving budget {reason}"),
    ):
        _budget(seconds=1)
    assert program.call_count == len(results)
