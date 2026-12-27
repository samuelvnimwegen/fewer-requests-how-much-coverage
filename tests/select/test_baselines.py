from pathlib import Path
from typing import cast

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select.baselines import (
    BaselineCatalog,
    FastPlusPlus,
    Greedy,
    LengthMatchedRandom,
    SuiteTexts,
    UniformRandom,
)
from lesstests.select.selection import CoverageMatrix
from lesstests.select.tied import TiedPicks
from lesstests.subject.java import JavaTest, Outcome


def _test(name: str) -> JavaTest:
    return JavaTest("suite.Api", name)


def _matrix(reaches: dict[str, set[str]], requests: dict[str, int] | None = None) -> CoverageMatrix:
    """Build a pool. A key that starts with `op` is an operation, every other key a status code."""
    per_test = {
        _test(name): CoverageSet(
            CoverageItem(Criterion.OPERATION if key.startswith("op") else Criterion.STATUS, key) for key in keys
        )
        for name, keys in reaches.items()
    }
    coverage = SuiteCoverage(per_test, CoverageSet.union(per_test.values()), {})
    counts = {_test(name): (requests or {}).get(name, 1) for name in reaches}
    return CoverageMatrix(coverage, counts, list(per_test))


def _names(tests: list[JavaTest]) -> str:
    return "".join(test.method for test in tests)


def test_greedy_takes_the_test_with_the_most_new_items_each_step() -> None:
    """Requirement: Greedy counts only the items not reached yet."""
    matrix = _matrix({"a": {"1", "2", "3"}, "b": {"1", "2", "4"}, "c": {"4", "5"}, "d": {"3"}})

    # After a, test c adds two new items and test b only one.
    assert _names(Greedy().order(matrix, 3)) == "acb"


def test_greedy_breaks_a_tie_by_fewest_requests_and_then_by_the_lower_id() -> None:
    matrix = _matrix({"a": {"1"}, "b": {"2"}, "c": {"3"}}, {"a": 2, "b": 1, "c": 1})
    assert _names(Greedy().order(matrix, 3)) == "bca"


def test_greedy_forgets_the_reached_items_when_no_test_adds_one() -> None:
    """Requirement: With places left and nothing new to reach, Greedy starts again over the tests not yet taken."""
    matrix = _matrix({"a": {"1", "2"}, "b": {"1", "2"}, "c": {"1"}, "d": set()}, {"a": 1, "b": 1, "c": 1, "d": 0})

    # Test a reaches everything. The second round takes b before the cheaper d, because b reaches two items again.
    assert _names(Greedy().order(matrix, 4)) == "abcd"


def test_greedy_draws_one_sorted_suite_of_the_size_of_selected() -> None:
    matrix = _matrix({"a": {"1"}, "b": {"2", "3"}, "c": {"4", "5", "6"}})
    greedy = Greedy()
    assert not greedy.seeded
    assert greedy.draw(matrix, [_test("a"), _test("b")], 1) == greedy.draw(matrix, [_test("a"), _test("c")], 2)
    assert _names(greedy.draw(matrix, [_test("a"), _test("b")], 1)) == "bc"


def test_greedy_cover_stops_when_the_wanted_items_are_reached() -> None:
    """Requirement: A greedy cover of some criteria ignores the items of the others."""
    matrix = _matrix({"a": {"op1", "1", "2", "3"}, "b": {"op2", "4"}, "c": {"op1", "op2"}, "d": {"5"}})
    assert _names(Greedy().cover(matrix, {Criterion.OPERATION})) == "c"
    assert _names(Greedy().cover(matrix, frozenset(Criterion))) == "abd"
    assert Greedy().cover(matrix, set()) == []


def test_greedy_counts_restcov_items_only() -> None:
    """Requirement: An item of another kind in the matrix, such as a traffic tuple, never steers Greedy."""
    matrix = _matrix({"a": {"1"}, "b": {"1", "2"}})
    items = cast(list[object], matrix.items)
    for traffic in (("fields", "GET /pets", "id"), ("fields", "GET /pets", "name")):
        matrix.reaches[0].append(len(items))
        items.append(traffic)

    # Test a reaches three items with the tuples and one without them. Test b reaches two RESTCov items.
    assert _names(Greedy().order(matrix, 2)) == "ba"
    assert _names(Greedy().cover(matrix, frozenset(Criterion))) == "b"
    assert Greedy().cover(matrix, {Criterion.OPERATION}) == []


def _texts(**texts: str) -> SuiteTexts:
    return SuiteTexts(SuiteTexts.CODE, {_test(name): text for name, text in texts.items()})


def test_fast_never_takes_a_twin_while_another_text_is_left() -> None:
    """Requirement: A test at distance zero from a taken test has no chance."""
    fast = FastPlusPlus(_texts(a="get pet", b="get pet", c="GET  pet", d="delete order", e="post user name"))
    matrix = _matrix({name: set() for name in "abcde"})
    for seed in range(40):
        suite = _names(fast.draw(matrix, [_test("a"), _test("b"), _test("c")], seed))
        assert len(suite) == 3 and "d" in suite and "e" in suite


def test_fast_fills_the_places_at_random_when_only_twins_are_left() -> None:
    fast = FastPlusPlus(_texts(a="same text", b="same text", c="same text", d="same text"))
    matrix = _matrix({name: set() for name in "abcd"})
    suites = {_names(fast.draw(matrix, [_test("a"), _test("b"), _test("c")], seed)) for seed in range(40)}
    assert suites == {"abc", "abd", "acd", "bcd"}


def test_fast_gives_the_same_suite_for_the_same_seed_and_picks_inside_the_pool() -> None:
    """Requirement: FAST++ only picks eligible tests, also when it holds the texts of more tests."""
    texts = {name: f"request {name} with body {name * 3}" for name in "abcdefgh"}
    fast = FastPlusPlus(_texts(**texts))
    matrix = _matrix({name: set() for name in "bdfh"})
    selected = [_test("b"), _test("d")]
    draws = [fast.draw(matrix, selected, seed) for seed in range(20)]
    assert draws == [fast.draw(matrix, selected, seed) for seed in range(20)]
    assert all(len(draw) == 2 and set(draw) <= set(matrix.tests) and draw == sorted(draw) for draw in draws)
    assert len({_names(draw) for draw in draws}) > 1
    assert fast.draw(matrix, [], 1) == []
    assert len(fast.draw(matrix, [_test(name) for name in "abcdef"], 1)) == 4


def test_fast_favours_the_test_that_is_far_from_the_taken_ones() -> None:
    """Requirement: The chance of a test grows with its squared distance to the nearest taken test."""
    fast = FastPlusPlus(_texts(a="pet pet pet pet", b="pet pet pet pet store", c="order user login"))
    matrix = _matrix({name: set() for name in "abc"})
    suites = [_names(fast.draw(matrix, [_test("a"), _test("b")], seed)) for seed in range(200)]

    # A uniform pick would give the near pair ab in a third of the draws.
    assert suites.count("ab") < 20


def _record(recording: Recording, name: str, target: str, body: bytes = b"") -> None:
    request = HttpRequest("POST", target, Headers(), Body(body))
    exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
    recording.save(RecordedTest(_test(name), Outcome.PASSED, 1.0, [exchange, exchange]))


JAVA = """package suite;

public class Api {
    @Test(description = "first")
    public void a() { given().get("/pets"); }

    @Test public void b() { if (true) { given().delete("/pets/1"); } }
}
"""


def test_texts_are_the_test_methods_of_the_project_copy(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.write_meta({"package": "suite"})
    _record(recording, "a", "/pets")
    _record(recording, "b", "/pets/1")
    folder = recording.project_folder / "src" / "test" / "java" / "suite"
    folder.mkdir(parents=True)
    (folder / "Api.java").write_text(JAVA)
    texts = SuiteTexts.of(recording)
    assert texts.kind == "test code"
    assert texts.texts[_test("a")] == '@Test(description = "first")\n    public void a() { given().get("/pets"); }'
    assert texts.texts[_test("b")].endswith('{ if (true) { given().delete("/pets/1"); } }')


@pytest.mark.parametrize("meta", [{"package": "suite"}, {}])
def test_texts_fall_back_to_the_recorded_requests_for_every_test(tmp_path: Path, meta: dict[str, str]) -> None:
    """Requirement: One missing method moves all tests to request text, so the vectors stay of one kind."""
    recording = Recording(tmp_path)
    recording.write_meta(meta)
    _record(recording, "a", "/pets?limit=2", b'{"name":"rex"}')
    _record(recording, "missing", "/users")
    folder = recording.project_folder / "src" / "test" / "java" / "suite"
    folder.mkdir(parents=True)
    (folder / "Api.java").write_text(JAVA)
    texts = SuiteTexts.of(recording)
    assert texts.kind == "recorded requests"
    assert texts.texts[_test("a")] == 'POST /pets?limit=2 {"name":"rex"}\nPOST /pets?limit=2 {"name":"rex"}'
    assert texts.texts[_test("missing")] == "POST /users \nPOST /users "


def test_the_catalog_builds_each_named_baseline_once_in_order(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.write_meta({})
    _record(recording, "a", "/pets")
    built = BaselineCatalog.build(["fast++", "greedy", "random", "greedy", "length-matched-random", "tied"], recording)
    assert [type(baseline) for baseline in built] == [
        FastPlusPlus,
        Greedy,
        UniformRandom,
        LengthMatchedRandom,
        TiedPicks,
    ]
    assert [baseline.name for baseline in built] == ["fast++", "greedy", "random", "length-matched-random", "tied"]
    assert sorted(BaselineCatalog.NAMES) == sorted(baseline.name for baseline in built)
    with pytest.raises(ValueError, match="Unknown baselines: fast-r"):
        BaselineCatalog.build(["random", "fast-r"], recording)
