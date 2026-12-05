import itertools
import json
from pathlib import Path

import pytest

from lesstests.cases.case import Case
from lesstests.cli import main
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.select.removal import CaseRemoval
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
        "Best removal of whole tests: 2 cases with 1 tests and 2 requests",
        "4 random fills: median 1 cases, best 2",
    ]
