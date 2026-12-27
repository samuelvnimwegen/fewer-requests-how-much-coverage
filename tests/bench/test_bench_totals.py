from lesstests.api_traffic.api_specification import ValueItem
from lesstests.bench.benchmark import BenchReport, BenchRun
from lesstests.bench.versions import SuiteVersion, VersionPlan
from lesstests.coverage.code import BenchCode
from lesstests.coverage.jacoco import CodeCounts, CodeKept
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion
from lesstests.subject.java import JavaTest


def _run(name: str, number: int, count: int) -> BenchRun:
    items = CoverageSet(CoverageItem(Criterion.PATH, f"/r{i}") for i in range(count))
    values = frozenset(ValueItem("GET /r", "query", "q", str(i)) for i in range(2 * count))
    return BenchRun(name, number, 1, 1.0, {"passed": 1}, 1, 0, items, values)


def test_the_median_share_reports_the_range_of_its_round_totals() -> None:
    versions = [
        SuiteVersion(name, [JavaTest("small.Api", "a")], CoverageSet(), frozenset(), 1)
        for name in ("Original", "Select")
    ]
    runs = [_run("Original", 1, 2), _run("Original", 2, 4), _run("Select", 1, 1), _run("Select", 2, 1)]
    full = CodeCounts(20, 10, 4)
    code = BenchCode(
        {
            ("Select", 1): CodeKept(CodeCounts(5, 3, 1), CodeCounts(10, 10, 2)),
            ("Select", 2): CodeKept(CodeCounts(5, 3, 1), full),
        },
        {1: CodeKept(full, full), 2: CodeKept(full, full)},
    )
    report = BenchReport(VersionPlan(versions), runs, code=code).markdown()
    row = next(line for line in report.splitlines() if line.startswith("| Select |"))
    assert "| 37.5% of 2 to 4 | 37.5% of 4 to 8 |" in row
    assert row.endswith("| 37.5% of 10 to 20 | 30.0% of 10 | 37.5% of 2 to 4 |")


def test_when_all_times_tie_the_one_sided_permutation_probability_is_one() -> None:
    versions = [
        SuiteVersion(name, [JavaTest("small.Api", "a")], CoverageSet(), frozenset(), 1)
        for name in ("Original", "Select")
    ]
    runs = [_run(version.name, number, 1) for version in versions for number in range(1, 15)]
    report = BenchReport(VersionPlan(versions), runs).markdown()
    assert "faster in 0 of 14 rounds, median change +0.0%, Wilcoxon signed rank p = 1.0000." in report
