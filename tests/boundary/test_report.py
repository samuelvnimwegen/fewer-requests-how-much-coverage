from pathlib import Path

from fake_boundary import ADD_PET, FAILING, GET_ORDER, FakeSession, make_recording
from fake_restcov import FakeRestCov

from lesstests.boundary.boundary_value_trials import BoundaryOptions, BoundaryStudy
from lesstests.boundary.report import BoundaryReport, Recovery
from lesstests.boundary.runs import PlanRuns, RunStore
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.subject.java import JavaTest


def _item(key: str, criterion: Criterion = Criterion.PATH) -> CoverageItem:
    return CoverageItem(criterion, key)


def test_recovery_counts_lost_recovered_beyond_and_dropped() -> None:
    recovery = Recovery(
        full=frozenset({1, 2, 3, 4}),
        kept=frozenset({1, 2}),
        arm=frozenset({1, 3, 9}),
        any_value=frozenset({1, 3, 4, 9, 10}),
    )
    assert recovery.counts() == {
        "full": 4,
        "kept": 2,
        "lost": 2,
        "recovered": 1,
        "recovered_any_value": 2,
        "beyond": 1,
        "beyond_any_value": 2,
        "dropped": 1,
    }
    items = frozenset({_item("a"), _item("b", Criterion.STATUS)})
    assert Recovery(items, items, items, items).only(Criterion.STATUS).counts()["full"] == 1


def test_the_report_measures_the_final_suite_and_every_kept_value(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    study = BoundaryStudy(recording, [GET_ORDER, ADD_PET], BoundaryOptions(two_way=True))
    with PlanRuns(RunStore(tmp_path / "store"), FakeSession(recording).open) as runs:
        result = study.run(runs)
    restcov = FakeRestCov()

    # The fake RESTCov makes one path item per request line. The dropped test reached order 1, which the kept ones
    # reach again with the lowest edge. Order 10 is reached by a kept value that the final suite does not carry.
    lines = {
        GET_ORDER: "GET /v2/store/order/5 HTTP/1.1",
        ADD_PET: "POST /v2/pet HTTP/1.1",
        FAILING: "GET /v2/store/order/1 HTTP/1.1",
    }
    per_test = {JavaTest.from_id(test): CoverageSet([_item(line)]) for test, line in lines.items()}
    full = CoverageSet.union(per_test.values())
    out = tmp_path / "out"
    report = BoundaryReport(study, result)
    coverage = report.coverage(SuiteCoverage(per_test, full, {}), restcov, out)
    assert restcov.measured == [out / "logs" / "final", out / "logs"]
    assert coverage["path"].counts() == coverage["all RESTCov items"].counts()
    assert coverage["path"].counts() == {
        "full": 3,
        "kept": 2,
        "lost": 1,
        "recovered": 1,
        "recovered_any_value": 1,
        "beyond": 0,
        "beyond_any_value": 1,
        "dropped": 1,
    }
    assert coverage["status"].counts()["full"] == 0
    assert coverage["parameter values"].counts()["full"] == 1
    assert coverage["parameter values"].counts()["beyond"] == 1

    data = report.data(coverage)
    assert data["arm"] == "Boundary, two way" and data["kept_tests"] == 2
    assert data["candidates"] == {
        "found": 4,
        "left_out_value_from_an_earlier_answer": 0,
        "left_out_no_type": 0,
        "left_out_past_the_list_cap": 0,
        "tried": 4,
        "with_a_kept_value": 3,
    }
    assert data["values"]["planned"] == 7 and data["values"]["same_as_own_value"] == 1
    assert (data["values"]["tried"], data["values"]["kept"]) == (6, 4)
    assert data["values"]["refused"] == {"service answered another status class": 2}
    assert data["values"]["by_limit"] == {
        "fallback": {"kept": 1, "refused": 2},
        "highest": {"kept": 1},
        "listed": {"kept": 1},
        "lowest": {"kept": 1},
    }
    assert data["cost"] == {
        "trial_runs": 6,
        "trial_seconds": 15.0,
        "final_runs": 6,
        "final_seconds": 15.0,
        "runs_made_now": 12,
        "changed_requests_per_suite_run": 2,
        "extra_requests_per_suite_run": 0,
    }
    assert data["unsafe_tests"] == {}
    assert data["recovered_items"] == [["path", "GET /v2/store/order/1 HTTP/1.1"]]
    assert set(data["plans"]) == {GET_ORDER, ADD_PET} and len(data["trials"]) == 7

    text = BoundaryReport.markdown(data)
    assert "# Boundary values: Boundary, two way" in text
    assert "* Values: 6 tried, 4 kept, 2 refused, 0 not applied, 1 the same as the test's own value." in text
    assert "* Refused, service answered another status class: 2." in text
    assert "| lowest | 1 | 0 | 0 |" in text
    assert "0 of 2 kept tests differ from Record in a final run." in text
    assert "| path | 3 | 2 | 1 | 1 | 1 | 0 | 1 | 1 |" in text
    assert "| server error on a valid value | POST /pet | body id | fallback | `7` | `1` | 200 | 500 |" in text
    assert "| valid value refused | POST /pet | body name | fallback | `'Rex'` | `''` | 200 | 400 | refused |" in text


def test_a_second_report_into_one_folder_does_not_count_the_logs_of_the_first(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    lines = {
        GET_ORDER: "GET /v2/store/order/5 HTTP/1.1",
        ADD_PET: "POST /v2/pet HTTP/1.1",
        FAILING: "GET /v2/store/order/1 HTTP/1.1",
    }
    per_test = {JavaTest.from_id(test): CoverageSet([_item(line)]) for test, line in lines.items()}
    suite = SuiteCoverage(per_test, CoverageSet.union(per_test.values()), {})

    def counts(kept: list[str], out: Path) -> dict[str, int]:
        study = BoundaryStudy(recording, kept, BoundaryOptions(two_way=True))
        with PlanRuns(RunStore(tmp_path / "store"), FakeSession(recording).open) as runs:
            result = study.run(runs)
        return BoundaryReport(study, result).coverage(suite, FakeRestCov(), out)["path"].counts()

    # The first report keeps a test that reaches order 1 with an edge. The second one keeps only the other test.
    assert counts([GET_ORDER, ADD_PET], tmp_path / "out")["recovered"] == 1
    again = counts([ADD_PET], tmp_path / "out")
    assert again == counts([ADD_PET], tmp_path / "fresh")
    assert again["recovered"] == 0 and again["recovered_any_value"] == 0
    assert not (tmp_path / "out" / "logs" / "final" / GET_ORDER).exists()


def test_a_report_cannot_delete_unrelated_logs(tmp_path: Path) -> None:
    import pytest

    recording = make_recording(tmp_path / "rec")
    study = BoundaryStudy(recording, [GET_ORDER], BoundaryOptions())
    with PlanRuns(RunStore(tmp_path / "store"), FakeSession(recording).open) as runs:
        result = study.run(runs)
    out = tmp_path / "out"
    (out / "logs").mkdir(parents=True)
    file = out / "logs" / "important"
    file.write_text("keep")
    with pytest.raises(ValueError, match="another output"):
        BoundaryReport(study, result).coverage(SuiteCoverage({}, CoverageSet(), {}), FakeRestCov(), out)
    assert file.read_text() == "keep"


def test_an_answer_only_translation_does_not_count_as_a_changed_request(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    study = BoundaryStudy(recording, [GET_ORDER], BoundaryOptions(two_way=True))
    with PlanRuns(RunStore(tmp_path / "store"), FakeSession(recording).open) as runs:
        result = study.run(runs)
    result.finals[GET_ORDER][0].wire["changed"].append({"edits": [], "carried": [], "translated_back": 1})
    assert BoundaryReport(study, result).data({})["cost"]["changed_requests_per_suite_run"] == 1


def test_a_previous_report_does_not_authorize_writing_through_links(tmp_path: Path) -> None:
    import pytest

    (tmp_path / ".boundary-files.json").write_text("[]")
    other = tmp_path / "other.md"
    other.write_text("keep")
    (tmp_path / "report.md").symlink_to(other)
    with pytest.raises(ValueError, match="another output"):
        BoundaryReport.check_output(tmp_path)
