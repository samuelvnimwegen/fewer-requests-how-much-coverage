from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.select.baselines import Greedy
from lesstests.select.named import NamedSuites
from lesstests.select.selection import CoverageMatrix
from lesstests.subject.java import JavaTest


def _test(name: str) -> JavaTest:
    return JavaTest("suite.Api", name)


def _suites(reaches: dict[str, set[str]], requests: dict[str, int], pool: str) -> tuple[NamedSuites, CoverageSet]:
    """Build the suites over a pool. A key that starts with `op` is an operation, every other key a status code."""
    per_test = {
        _test(name): CoverageSet(
            CoverageItem(Criterion.OPERATION if key.startswith("op") else Criterion.STATUS, key) for key in keys
        )
        for name, keys in reaches.items()
    }
    coverage = SuiteCoverage(per_test, CoverageSet.union(per_test.values()), {})
    counts = {_test(name): count for name, count in requests.items()}
    matrix = CoverageMatrix(coverage, counts, [_test(name) for name in pool])
    return NamedSuites(matrix, coverage, counts), coverage.full


REACHES = {
    "a": {"op1", "1", "2", "5"},
    "b": {"op2", "3", "4", "6"},
    "c": {"op1", "op2", "1", "2", "3", "4"},
    "e": {"op3"},
}
REQUESTS = {"a": 1, "b": 1, "c": 3, "e": 1}


def test_the_exact_suites_are_smaller_than_or_equal_to_the_greedy_ones() -> None:
    """Requirement: Selected keeps the fewest tests for each named set, Greedy stops when the set is reached."""
    suites, full = _suites(REACHES, REQUESTS, "abce")
    found = {suite.name: suite for suite in suites.build(greedy=True)}
    assert list(found) == ["regression-selected", "regression-greedy", "smoke-selected", "smoke-greedy"]
    methods = {name: "".join(test.method for test in suite.tests) for name, suite in found.items()}

    # Greedy starts with the wide test c and still needs a and b for one item each. Without c three tests are enough.
    assert methods == {
        "regression-selected": "abe",
        "regression-greedy": "abce",
        "smoke-selected": "ce",
        "smoke-greedy": "ce",
    }
    assert [suite.requests for suite in found.values()] == [3, 6, 4, 4]
    assert all(suite.coverage == full for name, suite in found.items() if name.startswith("regression"))
    assert found["smoke-selected"].to_dict(full) == {
        "suite": "smoke",
        "version": "selected",
        "kept": 2,
        "requests": 4,
        "lost": {**{criterion.value: 0 for criterion in Criterion}, "status": 2, "all": 2},
        "tests": ["suite.Api.c", "suite.Api.e"],
    }


def test_the_named_suites_keep_what_the_eligible_pool_reaches() -> None:
    """Requirement: A test outside the pool is never picked and its items are not asked for."""
    suites, full = _suites(REACHES, REQUESTS, "ab")
    found = {suite.name: suite for suite in suites.build(greedy=True)}
    assert [suite.tests for suite in found.values()] == [[_test("a"), _test("b")]] * 4

    # Only test e reaches the third operation, and e is not eligible.
    assert found["regression-selected"].to_dict(full)["lost"] == {
        **{criterion.value: 0 for criterion in Criterion},
        "operation": 1,
        "all": 1,
    }


def test_a_pool_without_items_gives_empty_suites() -> None:
    suites, _ = _suites({"a": set()}, {"a": 1}, "a")
    assert [suite.tests for suite in suites.build(greedy=True)] == [[], [], [], []]


def test_the_greedy_suites_are_built_only_when_asked() -> None:
    """Requirement: A study without the Greedy baseline gets the two exact suites and nothing else."""
    suites, full = _suites(REACHES, REQUESTS, "abce")
    found = suites.build(greedy=False)
    assert [suite.name for suite in found] == ["regression-selected", "smoke-selected"]
    assert found == [suite for suite in suites.build(greedy=True) if suite.version == "selected"]
    table = "\n".join(NamedSuites.table([suite.to_dict(full) for suite in found], {Criterion.STATUS: "Status codes"}))
    assert "Greedy" not in table and "| Smoke | Selected | 2 | 4 | 2 | 2 |" in table


def test_the_table_has_one_row_per_suite_and_version() -> None:
    suites, full = _suites(REACHES, REQUESTS, "abce")
    saved = [suite.to_dict(full) for suite in suites.build(greedy=True)]
    lines = NamedSuites.table(saved, {Criterion.OPERATION: "Operations", Criterion.STATUS: "Status codes"})
    assert lines[0] == "## Regression and smoke suites"
    assert "Greedy stops adding tests when the set is reached." in lines[2]
    assert lines[4] == "| Suite | Version | Tests | Requests | Operations | Status codes | All |"
    assert lines[-4:] == [
        "| Regression | Selected | 3 | 3 | 0 | 0 | 0 |",
        "| Regression | Greedy | 4 | 6 | 0 | 0 | 0 |",
        "| Smoke | Selected | 2 | 4 | 0 | 2 | 2 |",
        "| Smoke | Greedy | 2 | 4 | 0 | 2 | 2 |",
    ]


def test_parameter_values_are_reported_but_do_not_steer_greedy_or_regression() -> None:
    plain = CoverageSet([CoverageItem(Criterion.OPERATION, "GET /a")])
    extra = plain | CoverageSet([CoverageItem(Criterion.PARAMETER_VALUE, "GET /a query:on=true")])
    cheap, dear = _test("cheap"), _test("dear")
    coverage = SuiteCoverage({cheap: plain, dear: extra}, extra, {"parameter_value": 2})
    requests = {cheap: 1, dear: 2}
    matrix = CoverageMatrix(coverage, requests, [cheap, dear])
    assert Greedy().order(matrix, 1) == [cheap]
    for suite in NamedSuites(matrix, coverage, requests).build(greedy=True):
        assert suite.tests == [cheap]
        assert suite.to_dict(extra)["lost"]["parameter_value"] == 1
