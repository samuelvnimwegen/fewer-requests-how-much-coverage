import pytest

from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.coverage.traffic import TrafficCoverage
from lesstests.select.baselines import LengthMatchedRandom
from lesstests.select.selection import (
    Budget,
    CoverageMatrix,
    CoverageSelector,
    CoverBudget,
    RandomSelector,
    SmallestCover,
)
from lesstests.subject.java import JavaTest


def _test(name: str) -> JavaTest:
    return JavaTest("suite.Api", name)


def _matrix(reaches: dict[str, set[str]], requests: dict[str, int]) -> CoverageMatrix:
    per_test = {
        _test(name): CoverageSet(CoverageItem(Criterion.STATUS, key) for key in keys) for name, keys in reaches.items()
    }
    full = CoverageSet.union(per_test.values())
    coverage = SuiteCoverage(per_test, full, {})
    return CoverageMatrix(coverage, {_test(name): count for name, count in requests.items()}, list(per_test))


@pytest.mark.parametrize(
    ("share", "tests", "size"),
    [
        (0.75, 108, 81),
        (0.5, 161, 81),
        (0.25, 161, 40),
        (0.01, 10, 1),
        (29 / 100, 50, 15),
        (35 / 100, 90, 32),
        (1.4 / 100, 250, 4),
        (33.3 / 100, 500, 167),
    ],
)
def test_budget_rounds_halves_up_and_keeps_one(share: float, tests: int, size: int) -> None:
    assert Budget(share).size(tests) == size


@pytest.mark.parametrize("share", [0.0, -0.5, 1.5, float("nan"), float("inf")])
def test_budget_outside_0_to_100_percent_is_refused(share: float) -> None:
    with pytest.raises(ValueError, match="budget"):
        Budget(share)


@pytest.mark.parametrize(
    ("share", "label"), [(0.125, "12.5%"), (0.12, "12%"), (0.75, "75%"), (29 / 100, "29%"), (1.0, "100%")]
)
def test_budget_label_keeps_its_decimals(share: float, label: str) -> None:
    assert Budget(share).label == label


def test_selector_keeps_the_most_items() -> None:
    matrix = _matrix(
        {"wide": {"a", "b", "c"}, "left": {"a", "b"}, "right": {"d", "e"}, "single": {"d"}},
        {"wide": 1, "left": 1, "right": 1, "single": 1},
    )
    assert CoverageSelector().select(matrix, 2) == [_test("right"), _test("wide")]


def test_selector_breaks_coverage_ties_by_fewest_requests() -> None:
    matrix = _matrix({"costly": {"a", "b"}, "cheap": {"a", "b"}, "other": {"c"}}, {"costly": 5, "cheap": 1, "other": 1})
    assert CoverageSelector().select(matrix, 2) == [_test("cheap"), _test("other")]


def test_selector_without_items_keeps_the_cheapest_tests() -> None:
    matrix = _matrix({"a": set(), "b": set(), "c": set()}, {"a": 3, "b": 1, "c": 2})
    assert CoverageSelector().select(matrix, 2) == [_test("b"), _test("c")]


def test_random_draws_repeat_with_the_same_seed_and_differ_between_draws() -> None:
    matrix = _matrix({str(n): {str(n)} for n in range(20)}, {str(n): 1 for n in range(20)})
    budget = Budget(0.5)
    first = RandomSelector(RandomSelector.seed_for(1, budget, 1)).select(matrix, 10)
    again = RandomSelector(RandomSelector.seed_for(1, budget, 1)).select(matrix, 10)
    other = RandomSelector(RandomSelector.seed_for(1, budget, 2)).select(matrix, 10)
    assert first == again
    assert first != other
    assert len(first) == 10


def _sets(reaches: dict[str, set[str]]) -> dict[JavaTest, CoverageSet]:
    return {
        _test(name): CoverageSet(CoverageItem(Criterion.STATUS, key) for key in keys) for name, keys in reaches.items()
    }


def test_smallest_cover_keeps_every_item_with_the_fewest_tests_then_requests() -> None:
    candidates = _sets({"a": {"1", "2"}, "b": {"2", "3"}, "c": {"3"}, "d": {"1"}})
    requests = {_test("a"): 1, _test("b"): 1, _test("c"): 5, _test("d"): 1}
    target = CoverageSet.union(candidates.values())
    assert SmallestCover().select(candidates, requests, target) == [_test("a"), _test("b")]


def test_smallest_cover_only_needs_the_target_items() -> None:
    candidates = _sets({"a": {"1", "9"}, "b": {"2"}, "m": {"1", "2"}})
    requests = dict.fromkeys(candidates, 1)
    target = CoverageSet.union([candidates[_test("a")], candidates[_test("b")]]) - CoverageSet(
        [CoverageItem(Criterion.STATUS, "9")]
    )
    assert SmallestCover().select(candidates, requests, target) == [_test("m")]


def test_smallest_cover_refuses_a_target_nobody_reaches() -> None:
    candidates = _sets({"a": {"1"}})
    target = CoverageSet([CoverageItem(Criterion.STATUS, "2")])
    with pytest.raises(ValueError, match="No candidate reaches 1"):
        SmallestCover().select(candidates, {_test("a"): 1}, target)


@pytest.mark.parametrize(("share", "picked"), [(0, ["cheap"]), (0.5, ["wide"]), (0.67, ["other", "wide"])])
def test_partial_cover_keeps_restcov_and_rounds_up_the_combined_traffic_share(share: float, picked: list[str]) -> None:
    """Requirement: Every RESTCov item stays covered even when only a share of traffic is required."""
    candidates = _sets({"cheap": {"a"}, "wide": {"a"}, "costly": {"a"}, "other": set()})
    requests = {_test("cheap"): 1, _test("wide"): 10, _test("costly"): 20, _test("other"): 1}
    both = {_test("wide"), _test("costly")}
    traffic = TrafficCoverage({"commands": {("x",): both, ("y",): both}, "fields": {("z",): {_test("other")}}})
    target = CoverageSet.union(candidates.values())
    assert SmallestCover().select(candidates, requests, target, traffic, share) == [_test(name) for name in picked]


def test_traffic_share_counts_items_that_no_eligible_test_witnesses() -> None:
    """Requirement: Restricting the candidate tests must preserve the full traffic target."""
    eligible = _test("passing")
    traffic = TrafficCoverage({"fields": {("x",): {eligible}, ("y",): {_test("failed")}}})
    selector = SmallestCover()
    assert selector.select({eligible: CoverageSet()}, {eligible: 0}, CoverageSet(), traffic, 0.5) == [eligible]
    with pytest.raises(ValueError, match="eligible tests"):
        selector.select({eligible: CoverageSet()}, {eligible: 0}, CoverageSet(), traffic, 1)


def test_a_tiny_traffic_share_still_needs_a_test_that_shows_an_item() -> None:
    """Requirement: A required traffic item is never credited without a picked test that shows it."""
    wide, other = _test("wide"), _test("other")
    candidates = _sets({"wide": set(), "other": {"a"}})
    traffic = TrafficCoverage({"fields": {(str(i),): {wide} for i in range(100_000)}})
    target = CoverageSet.union(candidates.values())
    assert SmallestCover().select(candidates, {wide: 5, other: 1}, target, traffic, 0.00001) == [other, wide]


def test_matched_draw_samples_each_exact_length_without_replacement() -> None:
    """Requirement: Matched draws repeat by seed and keep the exact test lengths of Selected."""
    lengths = {str(i): i // 5 for i in range(20)}
    lengths["only_long_test"] = 10
    matrix = _matrix(dict.fromkeys(lengths, set()), lengths)
    selected = [_test(str(i)) for i in (0, 1, 6, 10, 11, 12)]
    selected.append(_test("only_long_test"))
    baseline = LengthMatchedRandom()
    draws = [baseline.draw(matrix, selected, seed) for seed in (1, 1, 2)]
    assert draws[0] == draws[1] != draws[2]
    for draw in draws:
        assert len(set(draw)) == len(selected)
        assert _test("only_long_test") in draw
        assert sorted(lengths[test.method] for test in draw) == [0, 0, 1, 2, 2, 2, 10]


def test_traffic_items_count_in_the_budget_program_and_in_its_cover() -> None:
    """Requirement: With a traffic family, Selected keeps the test that shows an item no other test shows."""
    reaches = {"green": {"a"}, "red": {"a"}, "other": {"b"}}
    per_test = {
        _test(name): CoverageSet(CoverageItem(Criterion.STATUS, key) for key in keys) for name, keys in reaches.items()
    }
    coverage = SuiteCoverage(per_test, CoverageSet.union(per_test.values()), {})
    requests = {_test("green"): 1, _test("red"): 2, _test("other"): 1}
    shown = {("GET /a", "400", "404"): {_test("red")}, ("GET /c", "200", "500"): {_test("outside")}}
    traffic = TrafficCoverage({"disagreements": shown})
    plain = CoverageMatrix(coverage, requests, list(per_test))
    matrix = CoverageMatrix(coverage, requests, list(per_test), traffic)
    assert matrix.items[-1] == ("disagreements", "GET /a", "400", "404") and len(matrix.items) == 3
    assert matrix.reaches == [[0], [1], [0, 2]]
    assert CoverageSelector().select(plain, 2) == [_test("green"), _test("other")]
    assert CoverageSelector().select(matrix, 2) == [_test("other"), _test("red")]
    assert CoverBudget().pick(plain, coverage, requests) == [_test("green"), _test("other")]
    assert CoverBudget().pick(matrix, coverage, requests) == [_test("other"), _test("red")]

    # An item only tests outside the pool show is no target, so a pool of passing tests still has a cover.
    passing = CoverageMatrix(coverage, requests, [_test("green"), _test("other")], traffic)
    assert passing.items == plain.items
    assert CoverBudget().pick(passing, coverage, requests) == [_test("green"), _test("other")]


def test_budget_does_not_accept_a_small_relative_error_in_the_request_count() -> None:
    reaches = ["2", "1", "2", "023", "34", "0134", "14", "234", "1"]
    costs = [100008, 100004, 100002, 100001, 100008, 100005, 100010, 100001, 100009]
    matrix = _matrix({str(i): set(row) for i, row in enumerate(reaches)}, {str(i): n for i, n in enumerate(costs)})
    chosen = CoverageSelector().select(matrix, 2)
    assert len(chosen) == 2
    assert set().union(*(set(reaches[int(test.method)]) for test in chosen)) == set("01234")
    assert sum(costs[int(test.method)] for test in chosen) == 200006


def test_prerequisites_change_the_optimum_instead_of_growing_the_pick() -> None:
    candidates = _sets({"dependent": {"a", "b"}, "setup": set(), "other": {"a", "b"}})
    requests = {_test("dependent"): 1, _test("setup"): 1, _test("other"): 3}
    target = CoverageSet.union(candidates.values())
    needs = [(_test("dependent"), _test("setup"))]
    assert SmallestCover().select(candidates, requests, target, requires=needs) == [_test("other")]
    timed = SmallestCover().solve(candidates, requests, target, requires=needs, seconds=10)
    assert timed.tests == [_test("other")]
    matrix = CoverageMatrix(SuiteCoverage(candidates, target, {}), requests, candidates, requires=needs)
    assert CoverageSelector().select(matrix, 1) == [_test("other")]


def test_empty_item_budget_cannot_keep_a_dependent_without_its_setup() -> None:
    matrix = _matrix({"expensive": set(), "cheap": set(), "other": set()}, {"expensive": 8, "cheap": 1, "other": 2})
    matrix.requires = [(_test("cheap"), _test("expensive"))]
    assert CoverageSelector().select(matrix, 1) == [_test("other")]


def test_partial_traffic_target_keeps_the_prerequisite_even_when_it_has_no_items() -> None:
    candidates = _sets({"root": set(), "child": set(), "other": {"a"}})
    root, child, other = _test("root"), _test("child"), _test("other")
    traffic = TrafficCoverage({"fields": {("x",): {child}, ("y",): {other}}})
    target = CoverageSet.union(candidates.values())
    chosen = SmallestCover().select(candidates, dict.fromkeys(candidates, 1), target, traffic, 0.75, [(child, root)])
    assert chosen == sorted([root, child, other])
