import json
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

import pytest
from fake_restcov import FakeRestCov

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.coverage.traffic import TrafficCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select import tied
from lesstests.select.baselines import BaselineCatalog
from lesstests.select.filling import FILLING_RULES, FewestRequests
from lesstests.select.selection import Budget, CoverageMatrix, CoverageSelector, CoverBudget
from lesstests.select.selection_comparison import SelectionStudy, StudyReport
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
    monkeypatch.setattr(TiedPicks, "_lightest", lambda self, matrix, worth, weights: [_test("b")])
    message = "must have 1 tests, 1 items and 1 requests like Selected, but this one has 1 tests, 2 items"
    with pytest.raises(ValueError, match=message):
        TiedPicks().draw(matrix, [_test("a")], 5)


def test_a_failed_solve_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    failed = SimpleNamespace(success=False, status=2, message="no luck")
    monkeypatch.setattr(tied, "milp", lambda *args, **kwargs: failed)
    with pytest.raises(RuntimeError, match="The tied pick program failed: no luck"):
        TiedPicks().draw(_matrix({"a": {"1"}, "b": {"1"}}), [_test("a")], 1)


def test_a_draw_that_hits_the_time_limit_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: A pick the solver could not prove the lightest in time is not a draw, even when one was found."""
    asked = {}

    def out_of_time(*args: object, **kwargs: dict[str, float]) -> SimpleNamespace:
        asked.update(kwargs["options"])
        return SimpleNamespace(success=False, status=1, message="Time limit reached", x=[1.0, 0.0, 1.0])

    monkeypatch.setattr(tied, "milp", out_of_time)
    with pytest.raises(RuntimeError, match="The tied pick was not proven the lightest in 2.5 seconds"):
        TiedPicks(seconds=2.5).draw(_matrix({"a": {"1"}, "b": {"1"}}), [_test("a")], 1)
    assert asked == {"mip_rel_gap": 0.0, "time_limit": 2.5}


def test_a_selected_test_outside_the_pool_is_an_error() -> None:
    """Requirement: The worth never drops a test in silence, or a draw could pass its own check with fewer tests."""
    matrix = _matrix({"a": {"1"}, "b": {"1"}})
    with pytest.raises(ValueError, match="1 tests of the pick are not in the pool"):
        PickWorth.of(matrix, [_test("a"), _test("zzz")])
    with pytest.raises(ValueError, match="not in the pool"):
        TiedPicks().draw(matrix, [_test("a"), _test("zzz")], 1)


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
    same = sum(suite.tests == selected.tests for suite in drawn)
    equal = f", {same} equal to Selected" if same else ""
    report = (out / "report.md").read_text()
    assert f"| 50% | 3 | Tied picks ({different} different in 20 draws{equal}) | 0.0 (0, 0) |" in report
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


def test_the_row_says_when_draws_are_selected_itself() -> None:
    """Requirement: A reader can tell one other pick drawn many times from Selected drawn many times."""
    full = {**{criterion.value: 0 for criterion in Criterion}, "all": 0}
    row = {"budget": 0.5, "kept": 1, "requests": 1, "lost": full}
    versions = [
        {**row, "version": "selected", "draw": 0, "tests": ["a"]},
        *({**row, "version": "tied", "draw": draw, "tests": ["a"]} for draw in (1, 2, 3)),
    ]
    result = {"tests": 2, "requests": 2, "pool": 2, "draws": 3, "full": full, "versions": versions}
    assert "| Tied picks (1 different in 3 draws, 3 equal to Selected) |" in StudyReport(result).markdown()
    versions[2]["tests"] = versions[3]["tests"] = ["b"]
    assert "| Tied picks (2 different in 3 draws, 1 equal to Selected) |" in StudyReport(result).markdown()
    versions[1]["tests"] = ["b"]
    assert "| Tied picks (1 different in 3 draws) |" in StudyReport(result).markdown()


def test_the_tied_picks_are_refused_with_another_filling_rule(tmp_path: Path) -> None:
    """Requirement: A tied pick holds the three counts of fewest-requests, which is not what the other rules aim at."""
    recording = _recording(tmp_path / "rec")
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    for rule in FILLING_RULES.values():
        if rule is FewestRequests:
            continue
        with pytest.raises(ValueError, match=f"hold the program of fewest-requests only.*filling rule {rule.name}"):
            SelectionStudy(
                recording, coverage, restcov, [Budget(0.5)], 2, 1, baselines=[TiedPicks()], filling_rule=rule
            )

        # The same rule without the tied picks is still fine.
        SelectionStudy(recording, coverage, restcov, [Budget(0.5)], 2, 1, filling_rule=rule)


def test_a_failed_draw_names_its_budget_and_draw(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: The error of a failed draw says where in the study it happened and stops the study."""
    recording = _recording(tmp_path / "rec")
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    calls = []

    def lightest(self: TiedPicks, matrix: CoverageMatrix, worth: PickWorth, weights: list[float]) -> list[JavaTest]:
        calls.append(worth)

        # Every second test is one test per path, a tied pick. The first two tests share a path and are one short.
        return matrix.tests[::2] if len(calls) < 2 else matrix.tests[:2]

    monkeypatch.setattr(TiedPicks, "_lightest", lightest)
    study = SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=5, seed=1, baselines=[TiedPicks()])
    message = "The tied pick of budget 50%, draw 2 failed. A tied pick must have 3 tests, 3 items and 3 requests"
    with pytest.raises(RuntimeError, match=message):
        study.run(tmp_path / "selection")
    assert not (tmp_path / "selection" / "selection.json").exists()


def test_a_report_without_tied_picks_does_not_name_them() -> None:
    full = {**{criterion.value: 0 for criterion in Criterion}, "all": 0}
    rows = [
        {"version": name, "budget": 0.5, "kept": 1, "requests": 1, "lost": full, "tests": [name]}
        for name in ("selected", "random")
    ]
    result = {"tests": 2, "requests": 2, "pool": 2, "draws": 1, "full": full, "versions": rows}
    assert "ied picks" not in StudyReport(result).markdown()


def test_tied_picks_count_parameter_values_when_selected_does(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec")
    restcov = FakeRestCov()
    measured = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    extra = CoverageSet([CoverageItem(Criterion.PARAMETER_VALUE, "GET /x query:on=true")])
    coverage = SuiteCoverage(
        {**measured.per_test, _test("b"): measured.per_test[_test("b")] | extra},
        measured.full | extra,
        {"parameter_value": 2},
    )
    study = SelectionStudy(
        recording, coverage, restcov, [Budget(0.5)], 8, 1, baselines=[TiedPicks()], parameter_values=True
    )
    suites = study.run(tmp_path / "selection")
    assert len(suites) == 9
    assert all(_test("b") in suite.tests and suite.coverage == coverage.full for suite in suites)


def test_tied_picks_count_traffic_when_selected_does(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec")
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    traffic = TrafficCoverage({"fields": {("GET /x", "flag"): {_test("b")}}})
    study = SelectionStudy(recording, coverage, restcov, [Budget(0.5)], 8, 1, baselines=[TiedPicks()], traffic=traffic)
    suites = study.run(tmp_path / "selection")
    assert len(suites) == 9
    assert all(_test("b") in suite.tests and suite.coverage == coverage.full for suite in suites)
