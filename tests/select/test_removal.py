import itertools
import json
from pathlib import Path

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.cases.case import Case
from lesstests.cli import main
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select.removal import CaseRemoval, KeptTests
from lesstests.subject.java import JavaTest, Outcome


def _case(name: str) -> Case:
    return Case("GET", (name,), None, 200, ())


def _removal() -> CaseRemoval:
    cases = {
        "a": {_case("1"), _case("2"), _case("3")},
        "b": {_case("1"), _case("4")},
        "c": {_case("5")},
        "d": {_case("2"), _case("3"), _case("4"), _case("5")},
    }
    return CaseRemoval(cases, {"a": 3, "b": 2, "c": 1, "d": 5})


def _brute_force(removal: CaseRemoval, budget: int) -> int:
    return max(
        removal.keep(list(tests)).cases
        for size in range(len(removal.tests) + 1)
        for tests in itertools.combinations(removal.tests, size)
        if sum(removal.requests[test] for test in tests) <= budget
    )


@pytest.mark.parametrize("budget", range(12))
def test_the_best_removal_matches_every_subset(budget: int) -> None:
    removal = _removal()
    best = removal.best(budget)
    assert best.cases == _brute_force(removal, budget)
    assert best.requests <= budget


def test_ties_go_to_the_fewest_requests() -> None:
    best = _removal().best(6)
    assert (best.tests, best.cases, best.requests) == (["a", "b", "c"], 5, 6)


def test_an_empty_budget_keeps_nothing() -> None:
    assert _removal().best(0).tests == []


def test_random_fills_repeat_with_their_seed_and_stay_within_the_budget() -> None:
    removal = _removal()
    fills = removal.random_fills(5, 20, seed=3)
    assert fills.fills == removal.random_fills(5, 20, seed=3).fills
    assert all(fill.requests <= 5 for fill in fills.fills)
    assert fills.best <= removal.best(5).cases
    assert 0 < fills.median <= fills.best


def _save(folder: Path, tests: dict[str, list[str]]) -> None:
    recording = Recording(folder)
    for name, paths in tests.items():
        exchanges = [
            Exchange(
                HttpRequest("GET", path, Headers(), Body(b"")),
                HttpResponse(200, "", Headers(), Body(json.dumps(None).encode())),
            )
            for path in paths
        ]
        recording.save(RecordedTest(JavaTest("api.PetTest", name), Outcome.PASSED, 1, exchanges))


def test_the_command_prints_removal_at_the_new_request_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _save(tmp_path / "a", {"one": ["/a", "/b"], "two": ["/c", "/c", "/c"]})
    _save(tmp_path / "b", {"loop": ["/a", "/b", "/c"]})
    main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "b"), "--removal", "--draws", "4"])
    assert capsys.readouterr().out.splitlines() == [
        "3 original cases, 3 kept, 0 lost, 0 new",
        "At 3 requests the new recording keeps 3 of 3 original cases.",
        "Most cases that whole original tests keep within 3 requests: 2 cases with 1 tests and 2 requests",
        "4 random fills within 3 requests: median 1 cases, best 2",
    ]


def test_the_command_counts_requests_and_kept_cases_apart(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _save(tmp_path / "a", {"one": ["/a", "/b"], "two": ["/c", "/c", "/c"]})
    _save(tmp_path / "b", {"loop": ["/a", "/a", "/b", "/new"]})
    arguments = ["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "b"), "--removal"]
    with pytest.raises(SystemExit) as stopped:
        main([*arguments, "--draws", "2", "--seed", "4"])
    assert stopped.value.code == 1
    assert capsys.readouterr().out.splitlines()[-4:] == [
        "3 original cases, 2 kept, 1 lost, 1 new",
        "At 4 requests the new recording keeps 2 of 3 original cases.",
        "Most cases that whole original tests keep within 4 requests: 2 cases with 1 tests and 2 requests",
        "2 random fills within 4 requests: median 1.5 cases, best 2",
    ]


def test_two_records_of_one_test_are_refused(tmp_path: Path) -> None:
    _save(tmp_path / "a", {"one": ["/a"]})
    record = next((tmp_path / "a" / "tests").iterdir())
    record.with_name("copy" + record.suffix).write_bytes(record.read_bytes())
    with pytest.raises(SystemExit, match="same test id"):
        main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "a")])


def test_a_budget_of_zero_keeps_only_tests_without_requests() -> None:
    removal = CaseRemoval({"a": {_case("1")}, "empty": set()}, {"a": 1, "empty": 0})
    assert removal.best(0) == KeptTests([], 0, 0)
    assert removal.random_fills(0, 3, seed=1).fills == [KeptTests(["empty"], 0, 0)] * 3


def test_a_budget_above_the_suite_keeps_every_case_with_the_fewest_requests() -> None:
    removal = _removal()
    best = removal.best(1000)
    assert best.cases == 5
    assert best.requests == 6
    assert all(fill.cases == 5 for fill in removal.random_fills(1000, 5, seed=2).fills)


def test_a_recording_without_tests_keeps_nothing() -> None:
    removal = CaseRemoval({}, {})
    assert removal.best(10) == KeptTests([], 0, 0)
    fills = removal.random_fills(10, 2, seed=1)
    assert (fills.median, fills.best) == (0, 0)


def test_two_tests_with_the_same_cases_count_them_once() -> None:
    removal = CaseRemoval({"a": {_case("1")}, "b": {_case("1")}}, {"a": 2, "b": 1})
    assert removal.best(3) == KeptTests(["b"], 1, 1)
    assert removal.keep(["a", "b"]).cases == 1


def test_seeds_repeat_and_differ() -> None:
    removal = CaseRemoval({str(n): {_case(str(n))} for n in range(8)}, {str(n): 1 for n in range(8)})
    first = removal.random_fills(3, 5, seed=7).fills
    assert first == removal.random_fills(3, 5, seed=7).fills
    assert first != removal.random_fills(3, 5, seed=8).fills


@pytest.mark.parametrize(("budget", "draws"), [(-1, 1), (3, 0)])
def test_a_negative_budget_or_no_draws_is_refused(budget: int, draws: int) -> None:
    with pytest.raises(ValueError):
        _removal().random_fills(budget, draws, seed=1)
    if budget < 0:
        with pytest.raises(ValueError):
            _removal().best(budget)


def test_the_command_refuses_zero_draws(tmp_path: Path) -> None:
    _save(tmp_path / "a", {"one": ["/a"]})
    with pytest.raises(SystemExit) as stopped:
        main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "a"), "--removal", "--draws", "0"])
    assert stopped.value.code == 2
