import json
from pathlib import Path

import pytest
from fake_restcov import FakeRestCov

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.jacoco import CodeCounts, CodeKept
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.coverage.traffic import TrafficCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select.baselines import FastPlusPlus, Greedy, SuiteTexts, UniformRandom
from lesstests.select.filling import MostDifferent
from lesstests.select.selection import Budget
from lesstests.select.selection_comparison import SelectionStudy, SmallerSuite, StudyReport
from lesstests.subject.java import JavaTest, Outcome


def _counts(**values: int) -> dict[str, int]:
    return {**{criterion.value: 0 for criterion in Criterion}, "all": 0, **values}


def test_smaller_suite_counts_what_it_loses() -> None:
    full = CoverageSet([CoverageItem(Criterion.PATH, "/a"), CoverageItem(Criterion.STATUS, "GET /a 200")])
    kept = CoverageSet([CoverageItem(Criterion.PATH, "/a")])
    suite = SmallerSuite("selected", Budget(0.5), 0, [JavaTest("s.A", "x")], kept, 3)
    assert suite.lost(full) == _counts(status=1, all=1)
    assert suite.to_dict(full)["kept"] == 1


def test_report_shows_full_selected_and_random_rows() -> None:
    result = {
        "tests": 4,
        "requests": 9,
        "pool": 4,
        "draws": 2,
        "full": _counts(path=2, all=2),
        "versions": [
            {"version": "selected", "budget": 0.5, "kept": 2, "requests": 3, "lost": _counts()},
            {"version": "random", "budget": 0.5, "kept": 2, "requests": 4, "lost": _counts(path=1, all=1)},
            {"version": "random", "budget": 0.5, "kept": 2, "requests": 6, "lost": _counts(path=2, all=2)},
        ],
    }
    lines = StudyReport(result).markdown().splitlines()
    assert "| 100% | 4 | Full suite | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 9 |" in lines
    assert "| 50% | 2 | Selected | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 |" in lines
    assert any(
        line.startswith("| 50% | 2 | Random | 1.5 (1, 2) |") and line.endswith("| 5.0 (4, 6) |") for line in lines
    )


def test_passing_only_sizes_budgets_from_the_pool(tmp_path: Path) -> None:
    """Requirement: Each comparison uses the eligible pool."""
    recording = Recording(tmp_path / "rec")
    outcomes = {"p1": Outcome.PASSED, "p2": Outcome.PASSED, "f1": Outcome.FAILED, "f2": Outcome.FAILED}
    for name, outcome in outcomes.items():
        request = HttpRequest("GET", f"/v2/{name}", Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(JavaTest("suite.Api", name), outcome, 1.0, [exchange]))
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    study = SelectionStudy(
        recording, coverage, restcov, [Budget(0.5)], draws=2, seed=1, passing_only=True, filling_rule=MostDifferent
    )

    # Half of the 2 passing tests is 1. Sizing from all 4 records would keep the whole pool.
    suites = study.run(tmp_path / "selection")
    assert suites[0].floor_size == 2 and suites[0].lost(coverage.full)["all"] == 3
    assert [len(suite.tests) for suite in suites] == [1] * 5
    assert all(test.method.startswith("p") for suite in suites for test in suite.tests)


def test_budgets_that_share_a_label_are_refused(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    coverage = SuiteCoverage({}, CoverageSet(), {})
    with pytest.raises(ValueError, match="label"):
        SelectionStudy(recording, coverage, FakeRestCov(), [Budget(0.5), Budget(0.5)], draws=1, seed=1)


def _code(lines: int, lost: tuple[str, ...] = (), classes: tuple[str, ...] = (), total: int = 100) -> dict[str, object]:
    return CodeKept(CodeCounts(lines, 2, 1), CodeCounts(total, 4, 2), lost, classes).to_dict()


def test_report_adds_the_server_code_each_version_keeps_and_lists_what_selected_lost() -> None:
    """Requirement: Each code metric ranks Selected against the draws and gives ties the same rank."""
    result = {
        "tests": 4,
        "requests": 9,
        "pool": 4,
        "draws": 3,
        "full": _counts(path=2, all=2),
        "versions": [
            {
                "version": "selected",
                "budget": 0.5,
                "kept": 2,
                "requests": 3,
                "lost": _counts(),
                "code": _code(99995, ("a.B.x()V",), ("a.B",), total=100000),
            },
            {
                "version": "random",
                "budget": 0.5,
                "kept": 2,
                "requests": 4,
                "lost": _counts(),
                "code": _code(60000, total=100000),
            },
            {
                "version": "random",
                "budget": 0.5,
                "kept": 2,
                "requests": 6,
                "lost": _counts(),
                "code": _code(62000, total=100000),
            },
            {
                "version": "random",
                "budget": 0.5,
                "kept": 2,
                "requests": 5,
                "lost": _counts(),
                "code": _code(99996, total=100000),
            },
        ],
    }
    report = StudyReport(result)
    lines = report.markdown().splitlines()
    assert "| 100% | 4 | Full suite | 100000 | 4 | 2 |  |  |" in lines
    assert "| 50% | 2 | Selected | 100.0% | 50.0% | 50.0% | 1 | 1 |" in lines
    assert (
        "| 50% | 2 | Random | 74.0% (60.0%, 100.0%), rank 2/4 | "
        "50.0% (50.0%, 50.0%), rank 1/4 | 50.0% (50.0%, 50.0%), rank 1/4 |  |  |"
    ) in lines
    lost = report.code_lost()
    assert "Classes that lost every method the full suite reached: 1. Methods no longer reached: 1." in lost
    assert "### Classes\n\n* `a.B`\n\n### Methods\n\n* `a.B.x()V`\n" in lost


def test_a_report_without_code_coverage_has_no_code_table() -> None:
    result = {
        "tests": 1,
        "requests": 1,
        "pool": 1,
        "draws": 0,
        "full": _counts(),
        "versions": [{"version": "selected", "budget": 0.5, "kept": 1, "requests": 1, "lost": _counts()}],
    }
    report = StudyReport(result)
    assert not report.has_code
    assert "Server code" not in report.markdown()


class FakeRecordingCode:
    def __init__(self) -> None:
        self.asked: tuple[dict[str, list[JavaTest]], list[JavaTest], frozenset[str]] | None = None

    def kept(
        self, versions: dict[str, list[JavaTest]], reference: list[JavaTest], listed: frozenset[str] = frozenset()
    ) -> dict[str, CodeKept]:
        self.asked = (versions, reference, listed)
        return {
            name: CodeKept(CodeCounts(len(tests), 0, 0), CodeCounts(len(reference), 0, 0))
            for name, tests in versions.items()
        }


def test_the_study_counts_every_smaller_suite_in_one_go_and_lists_only_selected(tmp_path: Path) -> None:
    """Requirement: Every version gets code counts and only Selected lists lost methods."""
    recording = Recording(tmp_path / "rec")
    for name in ("a", "b", "c", "d"):
        request = HttpRequest("GET", f"/v2/{name}", Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, [exchange]))
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    code = FakeRecordingCode()
    study = SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=2, seed=1, code=code)  # type: ignore[arg-type]
    suites = study.run(tmp_path / "selection")

    assert code.asked is not None
    versions, reference, listed = code.asked
    assert sorted(versions) == [
        "length-matched-random-50-1",
        "length-matched-random-50-2",
        "random-50-1",
        "random-50-2",
        "selected-50-0",
    ]
    assert len(reference) == 4
    assert listed == frozenset({"selected-50-0"})
    assert [suite.code.share("lines") for suite in suites if suite.code] == [0.5] * 5
    assert (tmp_path / "selection" / "code-lost.md").exists()

    # A later run without code coverage must not leave the old list behind.
    SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=2, seed=1).run(tmp_path / "selection")
    assert not (tmp_path / "selection" / "code-lost.md").exists()


def test_the_code_table_lists_the_largest_budget_first() -> None:
    def version(budget: float, lines: int) -> dict[str, object]:
        return {
            "version": "selected",
            "budget": budget,
            "kept": 1,
            "requests": 1,
            "lost": _counts(),
            "code": _code(lines),
        }

    result = {
        "tests": 4,
        "requests": 4,
        "pool": 4,
        "draws": 0,
        "full": _counts(),
        "versions": [version(0.25, 50), version(0.75, 90)],
    }
    lines = StudyReport(result).markdown().splitlines()
    rows = [line for line in lines if line.startswith(("| 75% | 1 | Selected | 90.0%", "| 25% | 1 | Selected | 50.0%"))]
    assert [row[:5] for row in rows] == ["| 75%", "| 25%"]


@pytest.mark.parametrize("name", ["random", "selected"])
def test_baselines_need_unique_names(tmp_path: Path, name: str) -> None:
    """Requirement: A baseline cannot reuse another baseline's name or the name selected."""
    baseline = UniformRandom()
    baseline.name = name
    with pytest.raises(ValueError, match="Baseline names"):
        SelectionStudy(
            Recording(tmp_path),
            SuiteCoverage({}, CoverageSet(), {}),
            FakeRestCov(),
            [],
            1,
            1,
            baselines=(UniformRandom(), baseline),
        )


def test_report_keeps_baseline_ids_separate() -> None:
    """Requirement: Baseline IDs that differ only in case get separate ranks."""
    rows = [
        {"version": name, "budget": 0.5, "kept": 1, "requests": 1, "lost": _counts(), "code": _code(lines)}
        for name, lines in [("selected", 50), ("fast-r", 40), ("FAST-R", 60)]
    ]
    report = StudyReport({"tests": 2, "requests": 2, "pool": 2, "draws": 1, "full": _counts(), "versions": rows})
    table = report.markdown()
    assert "| fast-r | 40.0% (40.0%, 40.0%), rank 1/2 |" in table
    assert "| FAST-R | 60.0% (60.0%, 60.0%), rank 2/2 |" in table


@pytest.mark.parametrize(
    ("gap", "endpoint", "label"), [(None, None, "n/a"), (0.5, 0.4, "40.0% to 50.0%"), (-0.5, -0.4, "-50.0% to -40.0%")]
)
def test_the_ceiling_report_shows_both_ends_of_an_unproven_gap(
    gap: float | None, endpoint: float | None, label: str
) -> None:
    """Every code table row lines up with the header and shows the available proof."""
    row = dict(budget=0.5, kept=1, requests=1, lost=_counts(), code=_code(40))
    result = dict(
        tests=2,
        pool=2,
        draws=1,
        requests=2,
        full=_counts(),
        versions=[
            dict(
                row,
                version="selected",
                gap_closed=gap,
                gap_closed_at_bound=endpoint,
                code_ceiling=dict(status="time limit", lines=44, bound=46, gap=2 / 44),
            ),
            dict(row, version="random"),
        ],
        minimum_code_covers={"0.95": dict(tests=["C.a"], lines=95, bound=1, status="optimal")},
    )
    report = StudyReport(result).markdown()
    table = report.split("## Server code kept per budget")[1].split("The ceiling picks")[0]
    assert {line.count("|") for line in table.splitlines() if line.startswith("|")} == {12}
    assert f"| 44 | {label} | time limit (upper bound 46, gap 4.5%) |" in table
    assert "| 95% | 1 | 95 | optimal | 1 |" in report


def test_the_study_draws_greedy_once_and_saves_the_named_suites(tmp_path: Path) -> None:
    """Requirement: A baseline without a seed gets one pick per budget, and the report shows it as plain numbers."""
    recording = Recording(tmp_path / "rec")
    for name, paths in (("a", 3), ("b", 2), ("c", 1), ("d", 1)):
        exchanges = [
            Exchange(HttpRequest("GET", f"/{name}/{i}", Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
            for i in range(paths)
        ]
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, exchanges))
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    texts = SuiteTexts(SuiteTexts.REQUESTS, {record.test: record.test.method * 2 for record in recording.records()})
    baselines = (UniformRandom(), Greedy(), FastPlusPlus(texts))
    out = tmp_path / "selection"
    study = SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=3, seed=1, baselines=baselines)
    suites = study.run(out)

    assert [suite.name for suite in suites if suite.version == "greedy"] == ["greedy-50-1"]
    assert [suite.version for suite in suites].count("fast++") == 3
    greedy = next(suite for suite in suites if suite.version == "greedy")
    assert [test.method for test in greedy.tests] == ["a", "b"]
    report = (out / "report.md").read_text()
    assert "| 50% | 2 | Greedy | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 5 |" in report
    assert "Greedy is one pick per budget, so it shows plain numbers." in report
    assert "FAST++ spreads its picks over the recorded requests of the tests" in report
    assert "| 50% | 2 | FAST++ | " in report

    saved = json.loads((out / "selection.json").read_text())
    assert saved["fast_text"] == "recorded requests"
    assert [(suite["suite"], suite["version"], suite["kept"]) for suite in saved["named"]] == [
        ("regression", "selected", 4),
        ("regression", "greedy", 4),
        ("smoke", "selected", 0),
        ("smoke", "greedy", 0),
    ]
    assert "| Regression | Selected | 4 | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |" in report
    assert "| Smoke | Greedy | 0 | 0 | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 7 |" in report

    # Every named suite with tests was measured on its own logs, like every budget version.
    assert {logs.name for logs in restcov.measured} >= {"regression-selected", "regression-greedy"}


def test_a_report_of_an_older_study_has_no_named_suites_and_no_fast_note() -> None:
    result = {
        "tests": 1,
        "requests": 1,
        "pool": 1,
        "draws": 0,
        "full": _counts(),
        "versions": [{"version": "selected", "budget": 0.5, "kept": 1, "requests": 1, "lost": _counts()}],
    }
    report = StudyReport(result).markdown()
    assert "Regression and smoke suites" not in report and "FAST++" not in report and "Greedy" not in report


def test_greedy_shows_plain_numbers_in_both_tables_also_with_one_draw() -> None:
    """Requirement: One pick has no spread and no rank. A seeded baseline keeps both, even with a single draw."""
    rows = [
        {"version": name, "budget": 0.5, "kept": 2, "requests": 3, "lost": _counts(path=1, all=1), "code": _code(lines)}
        for name, lines in [("selected", 50), ("greedy", 40), ("random", 60)]
    ]
    result = {"tests": 4, "requests": 9, "pool": 4, "draws": 1, "full": _counts(path=2, all=2), "versions": rows}
    lines = StudyReport(result).markdown().splitlines()
    assert "| 50% | 2 | Greedy | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 3 |" in lines
    assert "| 50% | 2 | Greedy | 40.0% | 50.0% | 50.0% |  |  |" in lines
    assert any(line.startswith("| 50% | 2 | Random | 1.0 (1, 1) |") for line in lines)
    assert any(line.startswith("| 50% | 2 | Random | 60.0% (60.0%, 60.0%), rank 2/2 |") for line in lines)


def _value_study(tmp_path: Path, parameter_values: bool) -> tuple[SuiteCoverage, list[SmallerSuite]]:
    """Two tests reach path a, but only the dearer one also sends a parameter value."""
    recording = Recording(tmp_path / "rec")
    sends = {"cheap": ["/v2/a"], "dear": ["/v2/a", "/v2/a"], "other": ["/v2/b"]}
    for name, targets in sends.items():
        exchanges = [
            Exchange(HttpRequest("GET", target, Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
            for target in targets
        ]
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, exchanges))
    restcov = FakeRestCov()
    measured = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    value = CoverageItem(Criterion.PARAMETER_VALUE, "GET /a query:on=true")
    per_test = {
        test: items | CoverageSet([value]) if test.method == "dear" else items
        for test, items in measured.per_test.items()
    }
    coverage = SuiteCoverage(per_test, measured.full | CoverageSet([value]), {"parameter_value": 2})
    study = SelectionStudy(recording, coverage, restcov, [Budget(2 / 3)], 1, 1, parameter_values=parameter_values)
    return coverage, study.run(tmp_path / "selection")


@pytest.mark.parametrize(("option", "kept", "lost"), [(False, "cheap", 1), (True, "dear", 0)])
def test_parameter_values_enter_the_program_only_with_the_option(
    tmp_path: Path, option: bool, kept: str, lost: int
) -> None:
    """Requirement: Without the option the pick is the old one. The values are counted either way."""
    coverage, suites = _value_study(tmp_path, option)
    assert sorted(test.method for test in suites[0].tests) == sorted([kept, "other"])
    assert suites[0].lost(coverage.full)["parameter_value"] == lost
    report = (tmp_path / "selection" / "report.md").read_text()
    assert "| Status classes | Parameter values | All | Requests |" in report
    assert ("all eight criteria" in report) is option


def test_keeping_parameter_values_needs_them_counted(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not counted"):
        SelectionStudy(
            Recording(tmp_path), SuiteCoverage({}, CoverageSet(), {}), FakeRestCov(), [], 1, 1, parameter_values=True
        )


def test_report_hides_parameter_values_that_were_not_counted() -> None:
    result = {"tests": 1, "requests": 1, "pool": 1, "draws": 0, "full": _counts(), "totals": {"path": 1}}
    report = StudyReport({**result, "versions": []}).markdown()
    assert "Parameter values" not in report
    assert "Selected keeps the seven RESTCov criteria." in report


def test_the_study_reports_what_each_version_keeps_of_the_red_tests(tmp_path: Path) -> None:
    """Requirement: With disagreements on, Selected keeps the red test and the report counts kept and lost."""
    recording = Recording(tmp_path / "rec")
    paths = {"green": "/v2/a", "same": "/v2/a", "red": "/v2/a", "alone": "/v2/b"}
    for name, path in paths.items():
        exchange = Exchange(HttpRequest("GET", path, Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
        outcome = Outcome.FAILED if name in {"red", "alone"} else Outcome.PASSED

        # The second request of `red` makes it the costlier pick wherever the items tie.
        exchanges = [exchange] * (2 if name == "red" else 1)
        recording.save(RecordedTest(JavaTest("suite.Api", name), outcome, 1.0, exchanges))
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    red, alone = JavaTest("suite.Api", "red"), JavaTest("suite.Api", "alone")
    traffic = TrafficCoverage({"disagreements": {("GET /a", "400", "200"): {red}, ("GET /b", "1", "2"): {alone}}})

    plain = SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=2, seed=1).run(tmp_path / "plain")
    assert alone in plain[0].tests and red not in plain[0].tests
    assert plain[0].red == {"tests": 1, "items": 1} and plain[0].traffic is None

    # The red table needs no family. It shows as soon as red tests reach an item that no passing test reaches.
    plain_lines = (tmp_path / "plain" / "report.md").read_text().splitlines()
    assert "| Budget | Kept | Version | Red tests | Items only red tests reach |" in plain_lines
    assert "| 100% | 4 | Full suite | 2 | 1 |" in plain_lines
    assert not any("Disagreements" in line for line in plain_lines)

    study = SelectionStudy(recording, coverage, restcov, [Budget(0.5), Budget(0.25)], draws=2, seed=1, traffic=traffic)
    suites = study.run(tmp_path / "selection")
    assert [test.method for test in suites[0].tests] == ["alone", "red"]
    assert suites[0].to_dict(coverage.full)["traffic"] == {"disagreements": 2}
    lines = (tmp_path / "selection" / "report.md").read_text().splitlines()
    columns = "Red tests | Items only red tests reach | Disagreements kept | Disagreements lost"
    assert f"| Budget | Kept | Version | {columns} |" in lines
    assert "| 100% | 4 | Full suite | 2 | 1 | 2 | 0 |" in lines
    assert "| 50% | 2 | Selected | 2 | 1 | 2 | 0 |" in lines
    assert "| 25% | 1 | Selected | 1 | 1 | 1 | 1 |" in lines
    assert any(line.startswith("| 50% | 2 | Random | ") and line.count("(") == 4 for line in lines)


def test_a_report_of_a_suite_without_red_only_items_has_no_red_table() -> None:
    result = {
        "tests": 1,
        "requests": 1,
        "pool": 1,
        "draws": 0,
        "full": _counts(),
        "red": {"tests": 0, "items": 0},
        "versions": [{"version": "selected", "budget": 0.5, "kept": 1, "requests": 1, "lost": _counts()}],
    }
    assert "red tests" not in StudyReport(result).markdown()


def test_select_can_report_counts_for_undecodable_commands(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    witnesses: dict[tuple[str, ...], set[JavaTest]] = {}
    for value in (b"\xff", b"\xfe"):
        test = JavaTest("suite.Api", value.hex())
        request = HttpRequest("GET", f"/x?command=%{value.hex()}", Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        recording.save(RecordedTest(test, Outcome.PASSED, 1.0, [exchange]))
        witnesses["GET /x", value.decode(errors="surrogateescape")] = {test}
    restcov = FakeRestCov()
    coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
    traffic = TrafficCoverage({"commands": witnesses})
    out = tmp_path / "selection"
    SelectionStudy(recording, coverage, restcov, [Budget(0.5)], draws=1, seed=1, traffic=traffic).run(out)
    summary = json.loads((out / "selection.json").read_text(encoding="utf-8"))
    assert summary["traffic"] == {"commands": 2}
    assert summary["versions"][0]["traffic"] == {"commands": 1}
    assert "Commands kept" in (out / "report.md").read_text(encoding="utf-8")
