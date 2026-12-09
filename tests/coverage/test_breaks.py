import json
from pathlib import Path

import pytest

from lesstests.coverage.breaks import SpecBreaks, SpecChecker
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion
from lesstests.coverage.traffic import TrafficCoverage
from lesstests.http.api import ApiDescription
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest
from lesstests.subject.java import JavaTest, Outcome

SPEC = {
    "swagger": "2.0",
    "basePath": "/v2",
    "securityDefinitions": {"api_key": {"type": "apiKey", "name": "api_key", "in": "header"}},
    "paths": {
        "/pet/findByStatus": {
            "get": {
                "parameters": [
                    {
                        "in": "query",
                        "name": "status",
                        "required": True,
                        "type": "array",
                        "items": {"type": "string", "enum": ["available", "sold"]},
                    }
                ],
                "security": [{"api_key": []}],
                "responses": {"200": {"schema": {"type": "array", "items": {"type": "object", "required": ["id"]}}}},
            }
        },
        "/pet": {
            "post": {
                "parameters": [
                    {
                        "in": "body",
                        "name": "body",
                        "required": True,
                        "schema": {"type": "object", "properties": {"status": {"enum": ["available"]}}},
                    }
                ],
                "responses": {"405": {}},
            }
        },
        "/ping": {"get": {"responses": {"201": {"schema": {"type": "string"}}}}},
    },
}

KEY = (("api_key", "secret"),)


def _exchange(
    method: str,
    target: str,
    status: int,
    answer: str = "",
    headers: tuple[tuple[str, str], ...] = KEY,
    body: str = "",
    kind: str = "application/json",
) -> Exchange:
    request = HttpRequest(method, target, Headers(headers), Body(body.encode()))
    return Exchange(request, HttpResponse(status, "", Headers((("Content-Type", kind),)), Body(answer.encode())))


@pytest.fixture
def checker(tmp_path: Path) -> SpecChecker:
    return SpecChecker(_api(tmp_path))


def _api(tmp_path: Path) -> ApiDescription:
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(SPEC))
    return ApiDescription.load(path)


@pytest.mark.parametrize(
    ("exchange", "rules"),
    [
        (_exchange("GET", "/v2/pet/findByStatus?status=sold", 200, '[{"id": 1}]'), []),
        (_exchange("GET", "/v2/pet/findByStatus?status=sold", 500), ["unlisted-status"]),
        (_exchange("GET", "/v2/pet/findByStatus", 200, "[]"), ["missing-required"]),
        (_exchange("GET", "/v2/pet/findByStatus", 400, headers=()), ["unlisted-status"]),
        (_exchange("GET", "/v2/pet/findByStatus?status=lost", 200, "[]"), ["unlisted-value"]),
        (_exchange("GET", "/v2/pet/findByStatus?status=sold", 200, "[]", headers=()), ["missing-key"]),
        (_exchange("GET", "/v2/pet/findByStatus?status=sold", 200, "[{}]"), ["answer-schema"]),
        (_exchange("GET", "/v2/pet/findByStatus?status=sold", 200, "<pets/>", kind="application/xml"), []),
        (_exchange("GET", "/v2/pet/findByStatus?status=sold", 200, "{oops"), []),
        (
            _exchange("POST", "/v2/pet", 200, body='{"status": "sold"}'),
            ["unlisted-status", "unlisted-value"],
        ),
        (_exchange("POST", "/v2/pet", 200), ["unlisted-status", "missing-required"]),
        (_exchange("POST", "/v2/pet", 405, body='{"status": "sold"}'), []),
        (_exchange("GET", "/v2/ping", 201, "Created", kind="text/plain"), []),
        (_exchange("GET", "/v2/ping", 201, '{"a": 1}'), ["answer-schema"]),
        (_exchange("GET", "/v2/nothing", 500), []),
    ],
)
def test_each_rule_flags_its_own_kind_of_break(checker: SpecChecker, exchange: Exchange, rules: list[str]) -> None:
    """Requirement: Only a 2xx answer can break the rules about the request, and a JSON answer is checked as JSON."""
    assert [rule for _, rule in checker.breaks(exchange)] == rules


def test_a_break_names_the_operation_of_the_description(checker: SpecChecker) -> None:
    assert checker.breaks(_exchange("GET", "/v2/pet/findByStatus", 404)) == [
        ("GET /pet/findByStatus", "unlisted-status")
    ]


def _record(name: str, outcome: Outcome, *exchanges: Exchange) -> RecordedTest:
    return RecordedTest(JavaTest("suite.Api", name), outcome, 1.0, list(exchanges))


def test_the_tally_counts_red_and_green_tests_per_rule(tmp_path: Path) -> None:
    """Requirement: A test counts once per rule, however many of its exchanges break it."""
    wrong = _exchange("GET", "/v2/pet/findByStatus?status=sold", 500)
    keyless = _exchange("GET", "/v2/pet/findByStatus?status=sold", 200, '[{"id": 1}]', headers=())
    records = [
        _record("red", Outcome.FAILED, wrong, wrong, keyless),
        _record("skipped", Outcome.SKIPPED, wrong),
        _record("green", Outcome.PASSED, keyless),
        _record("clean", Outcome.PASSED),
    ]
    breaks = SpecBreaks.of(records, _api(tmp_path))
    assert breaks.found[records[0].test] == {
        ("GET /pet/findByStatus", "unlisted-status"),
        ("GET /pet/findByStatus", "missing-key"),
    }
    assert breaks.flagged() == {
        "unlisted-status": {"red": 2, "green": 0},
        "missing-required": {"red": 0, "green": 0},
        "unlisted-value": {"red": 0, "green": 0},
        "missing-key": {"red": 1, "green": 1},
        "answer-schema": {"red": 0, "green": 0},
    }


def test_the_breaks_family_counts_only_red_tests(tmp_path: Path) -> None:
    """Requirement: One item per operation and broken rule, witnessed by the red tests that show it."""
    wrong = _exchange("GET", "/v2/pet/findByStatus?status=sold", 500)
    records = [
        _record("a", Outcome.FAILED, wrong),
        _record("b", Outcome.ERROR, _exchange("POST", "/v2/pet", 200), wrong),
        _record("green", Outcome.PASSED, wrong),
    ]
    full = CoverageSet(CoverageItem(Criterion.PATH, path) for path in ["/pet", "/pet/findByStatus"])
    traffic = TrafficCoverage.collect(records, _api(tmp_path), full, ("breaks",))
    a, b = records[0].test, records[1].test
    assert traffic.witnesses == {
        "breaks": {
            ("GET /pet/findByStatus", "unlisted-status"): {a, b},
            ("POST /pet", "unlisted-status"): {b},
            ("POST /pet", "missing-required"): {b},
        }
    }
