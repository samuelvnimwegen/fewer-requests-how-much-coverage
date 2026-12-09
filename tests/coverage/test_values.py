import gzip
import json
from pathlib import Path
from typing import Any

from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.coverage.values import DomainReader, ParameterValues, ValueDomain
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import JavaTest, Outcome

PETSTORE: dict[str, Any] = {
    "swagger": "2.0",
    "basePath": "/v2",
    "paths": {
        "/pet/findByStatus": {
            "get": {
                "parameters": [
                    {
                        "name": "status",
                        "in": "query",
                        "type": "array",
                        "items": {"type": "string", "enum": ["available", "pending", "sold"]},
                        "collectionFormat": "multi",
                    },
                    {"name": "sort", "in": "query", "type": "array", "items": {"enum": ["asc", "desc"]}},
                    {"name": "X-Dry", "in": "header", "type": "boolean"},
                    {"name": "q", "in": "query", "type": "string"},
                ]
            }
        },
        "/pet": {"post": {"parameters": [{"in": "body", "name": "body", "schema": {"$ref": "#/definitions/Pet"}}]}},
        "/pet/{petId}": {
            "post": {
                "parameters": [
                    {"name": "petId", "in": "path", "type": "string", "enum": ["a b", "c"]},
                    {"name": "status", "in": "formData", "type": "string", "enum": ["sold"]},
                ]
            }
        },
        "/user/createWithList": {
            "post": {
                "parameters": [
                    {"in": "body", "name": "body", "schema": {"type": "array", "items": {"$ref": "#/definitions/User"}}}
                ]
            }
        },
    },
    "definitions": {
        "Pet": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["available", "sold"]},
                "count": {"type": "integer", "enum": [1, 2]},
                "tags": {"type": "array", "items": {"$ref": "#/definitions/Tag"}},
                "owner": {"$ref": "#/definitions/User"},
            },
        },
        "Tag": {"properties": {"kind": {"enum": ["cute"]}, "parent": {"$ref": "#/definitions/Tag"}}},
        "User": {"properties": {"active": {"type": "boolean"}}},
    },
}

OPENAPI: dict[str, Any] = {
    "openapi": "3.0.0",
    "servers": [{"url": "/api"}],
    "components": {
        "parameters": {"mode": {"name": "mode", "in": "query", "schema": {"$ref": "#/components/schemas/Mode"}}},
        "schemas": {
            "Mode": {"type": "string", "enum": ["fast", "slow"]},
            "Base": {"properties": {"kind": {"enum": ["a"]}}},
        },
    },
    "paths": {
        "/items": {
            "parameters": [{"$ref": "#/components/parameters/mode"}],
            "get": {
                "parameters": [
                    {
                        "name": "tags",
                        "in": "query",
                        "explode": False,
                        "schema": {"items": {"enum": ["x", "y"]}, "type": "array"},
                    },
                    {"name": "cookie", "in": "cookie", "schema": {"type": "boolean"}},
                ]
            },
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "allOf": [{"$ref": "#/components/schemas/Base"}],
                                "oneOf": [{"properties": {"kind": {"enum": ["b"]}}}],
                            }
                        },
                        "application/x-www-form-urlencoded": {"schema": {"properties": {"flag": {"type": "boolean"}}}},
                    }
                }
            },
        }
    },
}


def _counter(tmp_path: Path, document: dict[str, Any]) -> ParameterValues:
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(document))
    return ParameterValues.load(path)


def _exchange(method: str, target: str, body: bytes = b"", *headers: tuple[str, str]) -> Exchange:
    request = HttpRequest(method, target, Headers(headers), Body(body))
    return Exchange(request, HttpResponse(200, "OK", Headers(), Body()))


def _keys(items: CoverageSet) -> set[str]:
    assert all(item.criterion is Criterion.PARAMETER_VALUE for item in items.items)
    return {item.key for item in items.items}


def test_reader_finds_every_closed_set_of_a_swagger_document() -> None:
    """Requirement: Enums and booleans count in every place, through refs, lists and cycles."""
    domains = DomainReader(PETSTORE).operations()
    assert domains["GET /pet/findByStatus"] == [
        ValueDomain("query", "status", ("available", "pending", "sold")),
        ValueDomain("query", "sort", ("asc", "desc"), ","),
        ValueDomain("header", "x-dry", (True, False)),
    ]
    assert set(domains["POST /pet"]) == {
        ValueDomain("body", "status", ("available", "sold")),
        ValueDomain("body", "count", (1, 2)),
        ValueDomain("body", "tags[].kind", ("cute",)),
        ValueDomain("body", "owner.active", (True, False)),
    }
    assert domains["POST /pet/{petId}"] == [
        ValueDomain("path", "petId", ("a b", "c")),
        ValueDomain("form", "status", ("sold",)),
    ]
    assert domains["POST /user/createWithList"] == [ValueDomain("body", "[].active", (True, False))]


def test_reader_follows_openapi_refs_branches_and_media_types() -> None:
    """Requirement: Shared parameters, schema refs, allOf and oneOf, JSON and form bodies all count, cookies do not."""
    domains = DomainReader(OPENAPI).operations()
    assert domains["GET /items"] == [
        ValueDomain("query", "mode", ("fast", "slow")),
        ValueDomain("query", "tags", ("x", "y"), ","),
    ]
    assert domains["POST /items"] == [
        ValueDomain("query", "mode", ("fast", "slow")),
        ValueDomain("body", "kind", ("a", "b")),
        ValueDomain("form", "flag", (True, False)),
    ]


def test_documented_counts_every_value(tmp_path: Path) -> None:
    assert _counter(tmp_path, PETSTORE).documented == 3 + 2 + 2 + 2 + 2 + 1 + 2 + 2 + 1 + 2


def test_query_header_path_and_form_values_are_read_as_text(tmp_path: Path) -> None:
    """Requirement: Lists split as described, booleans ignore case, values outside the set give nothing."""
    counter = _counter(tmp_path, PETSTORE)
    query = "status=sold&status=lost&status=pending&sort=asc,desc&q=x"
    found = counter.items(
        [
            _exchange("GET", f"/v2/pet/findByStatus?{query}", b"", ("x-DRY", "TRUE")),
            _exchange("POST", "/v2/pet/a%20b", b"status=sold", ("Content-Type", "application/x-www-form-urlencoded")),
            _exchange("POST", "/v2/pet/d"),
            _exchange("GET", "/v2/unknown?status=sold"),
        ]
    )
    assert _keys(found) == {
        "GET /pet/findByStatus query:status=sold",
        "GET /pet/findByStatus query:status=pending",
        "GET /pet/findByStatus query:sort=asc",
        "GET /pet/findByStatus query:sort=desc",
        "GET /pet/findByStatus header:x-dry=true",
        "POST /pet/{petId} path:petId=a b",
        "POST /pet/{petId} form:status=sold",
    }


def test_json_body_values_must_match_the_type(tmp_path: Path) -> None:
    """Requirement: The string "true" is not the boolean true, and a gzip body is unpacked."""
    counter = _counter(tmp_path, PETSTORE)
    pet = {"status": "sold", "count": "1", "tags": [{"kind": "cute"}, {"kind": "ugly"}], "owner": {"active": "true"}}
    users = [{"active": False}, {"active": 1}]
    found = counter.items(
        [
            _exchange("POST", "/v2/pet", json.dumps(pet).encode()),
            _exchange("POST", "/v2/user/createWithList", gzip.compress(json.dumps(users).encode())),
            _exchange("POST", "/v2/pet", b"not json"),
        ]
    )
    assert _keys(found) == {
        "POST /pet body:status=sold",
        "POST /pet body:tags[].kind=cute",
        "POST /user/createWithList body:[].active=false",
    }


def test_extend_adds_the_values_to_restcov_coverage(tmp_path: Path) -> None:
    counter = _counter(tmp_path, PETSTORE)
    a, b = JavaTest("s.A", "a"), JavaTest("s.A", "b")
    path = CoverageItem(Criterion.PATH, "/pet/findByStatus")
    coverage = SuiteCoverage({a: CoverageSet([path]), b: CoverageSet()}, CoverageSet([path]), {"path": 3})
    records = [
        RecordedTest(a, Outcome.PASSED, 1.0, [_exchange("GET", "/v2/pet/findByStatus?status=sold")]),
        RecordedTest(b, Outcome.FAILED, 1.0, []),
    ]
    extended = counter.extend(coverage, records)
    sold = CoverageItem(Criterion.PARAMETER_VALUE, "GET /pet/findByStatus query:status=sold")
    assert extended.per_test[a] == CoverageSet([path, sold])
    assert extended.full == CoverageSet([path, sold])
    assert extended.totals == {"path": 3, "parameter_value": counter.documented}
    assert extended.has_values and not coverage.has_values
    assert extended.only(Criterion.restcov()).per_test[a] == CoverageSet([path])
    assert extended.only(Criterion.restcov()).totals == {"path": 3}


def test_a_recording_without_its_description_counts_nothing(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"spec": str(tmp_path / "missing.json")})
    assert ParameterValues.for_recording(recording) is None
    (tmp_path / "missing.json").write_text(json.dumps(PETSTORE))
    assert ParameterValues.for_recording(recording) is not None


def test_restcov_criteria_leave_out_parameter_values() -> None:
    assert len(Criterion.restcov()) == 7 and Criterion.PARAMETER_VALUE not in Criterion.restcov()
