import json
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_restcov import FakeRestCov

from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.select import tied
from lesstests.select.baselines import BaselineCatalog
from lesstests.select.selection import Budget, CoverageMatrix, CoverageSelector, CoverBudget
from lesstests.select.study import SelectionStudy, StudyReport
from lesstests.select.tied import PickWorth, TiedPicks
from lesstests.subject.java import JavaTest, Outcome


def _test(name: str) -> JavaTest:
    return JavaTest("suite.Api", name)


def _pool(reaches: dict[str, set[str]], requests: dict[str, int] | None = None) -> tuple[CoverageMatrix, SuiteCoverage]:
    """Build a pool of tests that reach status items. A test without an entry in `requests` sends one."""
    per_test = {
        _test(name): CoverageSet(CoverageItem(Criterion.STATUS, key) for key in keys) for name, keys in reaches.items()
    }
    coverage = SuiteCoverage(per_test, CoverageSet.union(per_test.values()), {})
    counts = {_test(name): (requests or {}).get(name, 1) for name in reaches}
    return CoverageMatrix(coverage, counts, list(per_test)), coverage


def _matrix(reaches: dict[str, set[str]], requests: dict[str, int] | None = None) -> CoverageMatrix:
    return _pool(reaches, requests)[0]


def _names(tests: list[JavaTest]) -> str:
    return "".join(test.method for test in tests)


def _drawn(matrix: CoverageMatrix, selected: str, seeds: int = 60) -> set[str]:
    """Draw with the seeds 1 up to `seeds` and collect the picks."""
    picked = [_test(name) for name in selected]
    return {_names(TiedPicks().draw(matrix, picked, seed)) for seed in range(1, seeds + 1)}


def test_the_worth_of_a_pick_counts_its_tests_its_joined_items_and_its_requests() -> None:
    matrix = _matrix({"a": {"1", "2"}, "b": {"2", "3"}, "c": {"4"}}, {"a": 2, "b": 3, "c": 5})
    assert PickWorth.of(matrix, [_test("a"), _test("b")]) == PickWorth(tests=2, items=3, requests=5)
    assert PickWorth.of(matrix, []) == PickWorth(0, 0, 0)
    assert str(PickWorth(2, 3, 5)) == "2 tests, 3 items and 5 requests"


def test_every_draw_has_the_worth_of_selected() -> None:
    """Requirement: A tied pick has as many tests, reaches as many items and sends as many requests as Selected."""
    reaches = {"a": {"1", "2"}, "b": {"1", "2"}, "c": {"3"}, "d": {"3"}, "e": {"1"}, "f": set(), "g": {"2", "3"}}
    requests = {"a": 1, "b": 1, "c": 1, "d": 1, "e": 1, "f": 1, "g": 2}
    matrix = _matrix(reaches, requests)
    selected = CoverageSelector().select(matrix, 3)
    worth = PickWorth.of(matrix, selected)
    assert worth == PickWorth(tests=3, items=3, requests=3)
    for seed in range(1, 41):
        pick = TiedPicks().draw(matrix, selected, seed)
        assert pick == sorted(pick)
        assert PickWorth.of(matrix, pick) == worth


def test_the_draws_reach_every_tied_pick_and_nothing_else() -> None:
    """Requirement: Each pick with the worth of Selected can be drawn, and no other pick ever is."""
    reaches = {"a": {"1", "2"}, "b": {"1", "2"}, "c": {"3"}, "d": {"3"}, "e": {"1"}, "f": set(), "g": {"2", "3"}}
    matrix = _matrix(reaches, {"g": 2})
    worth = PickWorth(tests=3, items=3, requests=3)
    tied_picks = {
        _names(list(pick)) for pick in combinations(matrix.tests, 3) if PickWorth.of(matrix, list(pick)) == worth
    }

    # At least one of a and b, at least one of c and d, and never the dear g.
    assert len(tied_picks) == 12
    assert _drawn(matrix, "ace", seeds=300) == tied_picks


def test_a_seed_always_gives_the_same_pick_and_seeds_differ() -> None:
    matrix = _matrix({name: {"1"} for name in "abcdefgh"})
    selected = [_test("a"), _test("b"), _test("c")]
    assert TiedPicks().draw(matrix, selected, 7) == TiedPicks().draw(matrix, selected, 7)
    assert len(_drawn(matrix, "abc")) > 10


def test_a_pick_that_reaches_more_items_than_selected_is_not_tied() -> None:
    """Requirement: The item count is an equality, also when Selected is not the best pick of its size."""
    matrix = _matrix({"a": {"1"}, "b": {"1", "2"}, "c": {"1"}})
    assert _drawn(matrix, "a") == {"a", "c"}


def test_a_pick_with_other_requests_is_not_tied() -> None:
    matrix = _matrix({"a": {"1"}, "b": {"1"}, "c": {"1"}, "d": {"1"}}, {"a": 1, "b": 2, "c": 1, "d": 3})
    assert _drawn(matrix, "a") == {"a", "c"}
    assert _drawn(matrix, "b") == {"b"}

    # Two requests more than the cheapest pair can be spent in two ways.
    assert _drawn(matrix, "ad") == {"ad", "cd"}


def test_tied_counts_the_items_and_does_not_ask_for_the_same_ones() -> None:
    """Requirement: A pick that reaches other items is tied when it reaches as many."""
    matrix = _matrix({"a": {"1"}, "b": {"2"}, "c": {"1", "2"}}, {"c": 2})
    assert _drawn(matrix, "a") == {"a", "b"}


def test_a_pool_without_items_is_tied_on_tests_and_requests() -> None:
    matrix = _matrix({"a": set(), "b": set(), "c": set()}, {"a": 1, "b": 1, "c": 2})
    assert not matrix.items
    assert _drawn(matrix, "a") == {"a", "b"}
    assert _drawn(matrix, "ac") == {"ac", "bc"}


def test_an_empty_selected_suite_has_one_tied_pick() -> None:
    assert TiedPicks().draw(_matrix({"a": {"1"}, "b": set()}), [], 1) == []


def test_the_smallest_cover_has_tied_picks_too() -> None:
    """Requirement: The tied picks of a smallest cover are the other smallest covers with as few requests."""
    matrix, coverage = _pool({"a": {"1"}, "b": {"1"}, "c": {"2"}, "d": {"2"}, "e": {"1", "2"}}, {"e": 3})
    cover = CoverBudget().pick(matrix, coverage, dict(zip(matrix.tests, matrix.requests, strict=True)))

    # Test e covers both items alone, so it is the one smallest cover.
    assert _names(cover) == "e"
    assert _drawn(matrix, "e") == {"e"}

    # Without e a cover needs one test per item, and each item has two.
    matrix, coverage = _pool({"a": {"1"}, "b": {"1"}, "c": {"2"}, "d": {"2"}})
    cover = CoverBudget().pick(matrix, coverage, dict(zip(matrix.tests, matrix.requests, strict=True)))
    assert _drawn(matrix, _names(cover)) == {"ac", "ad", "bc", "bd"}


def test_a_draw_that_is_not_tied_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: Every draw is counted again without the solver, and a wrong one stops the study."""
    matrix = _matrix({"a": {"1"}, "b": {"1", "2"}}, {"a": 1, "b": 1})
    monkeypatch.setattr(TiedPicks, "_lightest", classmethod(lambda cls, matrix, worth, weights: [_test("b")]))
    message = "must have 1 tests, 1 items and 1 requests like Selected, but the draw of seed 5 has 1 tests, 2 items"
    with pytest.raises(ValueError, match=message):
        TiedPicks().draw(matrix, [_test("a")], 5)


def test_a_failed_solve_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tied, "milp", lambda *args, **kwargs: SimpleNamespace(success=False, message="no luck"))
    with pytest.raises(RuntimeError, match="The tied pick program failed: no luck"):
        TiedPicks().draw(_matrix({"a": {"1"}, "b": {"1"}}), [_test("a")], 1)


def _recording(folder: Path) -> Recording:
    """Six tests with one request each. Two paths are reached by two tests each, two tests share a third path."""
    recording = Recording(folder)
    for name, path in (("a", "/x"), ("b", "/x"), ("c", "/y"), ("d", "/y"), ("e", "/z"), ("f", "/z")):
        exchange = Exchange(HttpRequest("GET", path, Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(_test(name), Outcome.PASSED, 1.0, [exchange]))
    return recording


def test_the_study_saves_the_tied_picks_and_the_report_counts_the_different_ones(tmp_path: Path) -> None:
    """Requirement: The tied picks go through the study like any baseline with a seed."""
    recording = _recording(tmp_path / "rec")
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    baselines = BaselineCatalog.build(["random", "tied"], recording)
    out = tmp_path / "selection"
    suites = SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=20, seed=1, baselines=baselines).run(out)

    selected = next(suite for suite in suites if suite.version == "selected")
    drawn = [suite for suite in suites if suite.version == "tied"]
    assert [suite.name for suite in drawn] == [f"tied-50-{draw}" for draw in range(1, 21)]
    assert all(len(suite.tests) == 3 and suite.coverage == selected.coverage for suite in drawn)
    assert all(suite.requests == selected.requests for suite in drawn)

    # One test per path, so there are eight tied picks.
    different = len({tuple(suite.tests) for suite in drawn})
    assert 1 < different <= 8
    report = (out / "report.md").read_text()
    assert f"| 50% | 3 | Tied picks ({different} different in 20 draws) | 0.0 (0, 0) |" in report
    assert "Their draws are not spread evenly over all such suites." in report
    saved = json.loads((out / "selection.json").read_text())
    assert sum(version["version"] == "tied" for version in saved["versions"]) == 20


def test_the_tied_picks_leave_selected_and_random_as_they_were(tmp_path: Path) -> None:
    """Requirement: Asking for the tied picks changes no other version of the study."""
    recording = _recording(tmp_path / "rec")
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    saved = []
    for names in (["random"], ["random", "tied"]):
        baselines = BaselineCatalog.build(names, recording)
        out = tmp_path / "-".join(names)
        SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=4, seed=1, baselines=baselines).run(out)
        versions = json.loads((out / "selection.json").read_text())["versions"]
        saved.append([version for version in versions if version["version"] != "tied"])
    assert saved[0] == saved[1]


def test_a_report_without_tied_picks_does_not_name_them() -> None:
    full = {**{criterion.value: 0 for criterion in Criterion}, "all": 0}
    rows = [
        {"version": name, "budget": 0.5, "kept": 1, "requests": 1, "lost": full, "tests": [name]}
        for name in ("selected", "random")
    ]
    result = {"tests": 2, "requests": 2, "pool": 2, "draws": 1, "full": full, "versions": rows}
    assert "ied picks" not in StudyReport(result).markdown()
