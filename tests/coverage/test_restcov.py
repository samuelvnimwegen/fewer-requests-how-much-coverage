import os
from pathlib import Path
from typing import Any

import pytest
from fake_restcov import FakeReport, FakeRestCov

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, RestCov, RestCovReport, SuiteCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome


def _report(**metrics: int) -> dict[str, Any]:
    """A small coverage.json in RESTCov's shape, with one covered and one untouched operation."""
    defaults = {
        "covered_paths": 1,
        "total_paths": 2,
        "covered_ops": 1,
        "total_ops": 2,
        "param_seen": 1,
        "param_total": 2,
        "req_ct_seen": 1,
        "req_ct_total": 3,
        "resp_ct_seen": 1,
        "resp_ct_total": 2,
        "status_seen": 2,
        "status_total": 4,
        "status_class_seen": 2,
        "status_class_total": 3,
        "total_requests": 3,
    }
    return {
        "metrics": {**defaults, **metrics},
        "seen_paths": ["/pet"],
        "seen_ops": [{"path": "/pet", "method": "POST"}],
        "operations": [
            {
                "path": "/pet",
                "method": "POST",
                "documented_statuses": ["200", "405", "default"],
                "documented_request_content_types": ["application/json", "application/xml", "*/*"],
                "documented_response_content_types": ["application/json"],
                "documented_parameters": [{"name": "body", "in": "body"}],
                "requests": 3,
                "seen_statuses": ["200", "405", "500"],
                "seen_request_content_types": ["application/json", "text/plain"],
                "seen_response_content_types": ["application/json"],
                "seen_parameters": [["body", "body"]],
            },
            {
                "path": "/pet/{petId}",
                "method": "GET",
                "documented_statuses": ["200"],
                "documented_request_content_types": [],
                "documented_response_content_types": ["application/json"],
                "documented_parameters": [{"name": "petId", "in": "path"}],
                "requests": 0,
                "seen_statuses": [],
                "seen_request_content_types": [],
                "seen_response_content_types": [],
                "seen_parameters": [],
            },
        ],
    }


def test_report_items_follow_restcov_counting() -> None:
    report = RestCovReport(_report())
    report.check()
    assert set(report.items().items) == {
        CoverageItem(Criterion.PATH, "/pet"),
        CoverageItem(Criterion.OPERATION, "POST /pet"),
        CoverageItem(Criterion.PARAMETER, "POST /pet body:body"),
        CoverageItem(Criterion.REQUEST_TYPE, "POST /pet application/json"),
        CoverageItem(Criterion.RESPONSE_TYPE, "POST /pet application/json"),
        CoverageItem(Criterion.STATUS, "POST /pet 200"),
        CoverageItem(Criterion.STATUS, "POST /pet 405"),
        CoverageItem(Criterion.STATUS_CLASS, "POST /pet 2xx"),
        CoverageItem(Criterion.STATUS_CLASS, "POST /pet 4xx"),
    }
    assert report.totals()["status"] == 4


def test_check_fails_when_counts_differ() -> None:
    with pytest.raises(ValueError, match="status"):
        RestCovReport(_report(status_seen=3)).check()


def test_coverage_set_counts_and_differences() -> None:
    a = CoverageSet([CoverageItem(Criterion.PATH, "/a"), CoverageItem(Criterion.STATUS, "GET /a 200")])
    b = CoverageSet([CoverageItem(Criterion.PATH, "/a")])
    assert (a - b).counts()["status"] == 1
    assert CoverageSet.union([a, b]) == a
    assert CoverageSet.from_list(a.to_list()) == a


def test_suite_coverage_survives_a_round_trip(tmp_path: Path) -> None:
    item = CoverageItem(Criterion.OPERATION, "GET /a")
    coverage = SuiteCoverage({JavaTest("a.B", "c"): CoverageSet([item])}, CoverageSet([item]), {"path": 2})
    coverage.save(tmp_path / "coverage.json")
    loaded = SuiteCoverage.load(tmp_path / "coverage.json")
    assert loaded.per_test == coverage.per_test
    assert loaded.full == coverage.full
    assert loaded.of([JavaTest("a.B", "c")]) == coverage.full


@pytest.mark.skipif("LESSTESTS_RESTCOV" not in os.environ, reason="needs RESTCov, set LESSTESTS_RESTCOV")
def test_real_restcov_example_matches_its_own_metrics(tmp_path: Path) -> None:
    script = Path(os.environ["LESSTESTS_RESTCOV"])
    example = script.parent / "examples" / "petstore"
    report = RestCov(script, example / "openapi.json").measure(example / "logs", tmp_path)
    assert report.items().count(Criterion.OPERATION) == report.metrics["covered_ops"]


def test_restcov_output_that_is_not_text_still_gives_its_error(tmp_path: Path) -> None:
    script = tmp_path / "restcov.py"
    script.write_text("import sys\nsys.stderr.buffer.write(b'bad \\xff\\xfe byte')\nsys.exit(1)\n")
    with pytest.raises(RuntimeError, match="bad"):
        RestCov(script, tmp_path / "spec.json").measure(tmp_path / "logs", tmp_path / "out")


class TestSuiteCoverageMeasure:
    """Check that the union of individual items matches the whole suite."""

    empty_test = JavaTest("suite.Api", "empty")

    @pytest.fixture
    def recording(self, tmp_path: Path) -> Recording:
        """Record two tests that reach distinct items and one without requests."""
        recording = Recording(tmp_path / "recording")
        for name in ("a", "b"):
            request = HttpRequest("GET", f"/{name}", Headers(), Body())
            exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
            recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1.0, [exchange]))
        recording.save(RecordedTest(self.empty_test, Outcome.PASSED, 1.0))
        return recording

    @pytest.mark.parametrize(
        "removed",
        [
            pytest.param({CoverageItem(Criterion.PATH, "GET /b HTTP/1.1")}, id="swapped_item"),
            pytest.param(set(), id="extra_suite_item"),
        ],
    )
    def test_rejects_mismatched_items(
        self, recording: Recording, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, removed: set[CoverageItem]
    ) -> None:
        """Add a suite item and optionally remove an original item."""
        restcov = FakeRestCov()
        measure = restcov.measure

        def change_suite_report(logs: Path, out: Path) -> RestCovReport:
            """Change only the items reported for the whole suite."""
            report = measure(logs, out)
            if logs != recording.logs_folder:
                return report
            original = report.items()
            added = CoverageItem(Criterion.PATH, "GET /c HTTP/1.1")
            changed = CoverageSet((original.items - removed) | {added})
            assert changed.count(Criterion.PATH) == original.count(Criterion.PATH) + 1 - len(removed)
            return FakeReport(changed)

        monkeypatch.setattr(restcov, "measure", change_suite_report)
        message = "^The items of the single tests do not add up to the items of the whole suite$"
        with pytest.raises(ValueError, match=message):
            SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")

    def test_accepts_matching_items(self, recording: Recording, tmp_path: Path) -> None:
        """Keep both reached items and retain the test that made no requests."""
        restcov = FakeRestCov()
        coverage = SuiteCoverage.measure(recording, restcov, tmp_path / "coverage")
        expected = {
            JavaTest("suite.Api", name): CoverageSet([CoverageItem(Criterion.PATH, f"GET /{name} HTTP/1.1")])
            for name in ("a", "b")
        }
        expected[self.empty_test] = CoverageSet()
        assert coverage.per_test == expected
        assert coverage.full == CoverageSet.union(expected.values())
        assert recording.logs_of(self.empty_test) not in restcov.measured


def test_coverage_json_preserves_an_undecodable_query_byte(tmp_path: Path) -> None:
    test = JavaTest("a.B", "c")
    key = "GET /a " + b"\xff".decode("utf-8", errors="surrogateescape")
    items = CoverageSet([CoverageItem(Criterion.PARAMETER, key)])
    path = tmp_path / "coverage.json"
    SuiteCoverage({test: items}, items, {"parameter": 1}).save(path)
    assert r"\udcff" in path.read_text(encoding="utf-8")
    loaded = SuiteCoverage.load(path)
    assert loaded.full == items
    assert loaded.per_test == {test: items}
