from pathlib import Path

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select.filling import FillPool, MostDifferent
from lesstests.select.selection import CoverageMatrix
from lesstests.subject.java import JavaTest, Outcome


def test_equal_traffic_scores_with_different_column_orders_use_the_first_id(tmp_path: Path) -> None:
    tests = [JavaTest("small.Api", name) for name in ("a", "b", "floor")]
    shared = [f"s{i}" for i in range(17)]
    records = {}
    for test, prefix in zip(tests, ("a", "z", ""), strict=True):
        names = shared + ([f"{prefix}{i}" for i in range(7)] if prefix else [])
        query = "&".join(f"{key}=1" for key in names)
        request = HttpRequest("GET", f"/api/pets?{query}", Headers(), Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        records[test] = RecordedTest(test, Outcome.PASSED, 1, [exchange])
    recording = Recording(tmp_path)
    recording.write_meta({"restcov_base_path": "/api"})
    coverage = SuiteCoverage(dict.fromkeys(tests, CoverageSet()), CoverageSet(), {})
    requests = dict.fromkeys(tests, 1)
    pool = FillPool(CoverageMatrix(coverage, requests, tests), coverage, requests, records, recording, 1)
    # Both additions have exactly seven new tokens of the same weight.
    assert MostDifferent(pool).fill(tests[-1:], tests[:2], 1) == [tests[0]]
