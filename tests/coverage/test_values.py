import gzip
import json
from pathlib import Path
from typing import Any

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion, SuiteCoverage
from lesstests.coverage.values import DomainReader, ParameterValues, ValueDomain
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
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
    extended = counter.extend(coverage, counter.count(records))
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


def _document(paths: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"openapi": "3.0.0", "paths": paths, **extra}


FULL = {"name": "full", "in": "query", "schema": {"type": "boolean"}}


def test_paths_with_several_names_in_one_segment_are_split(tmp_path: Path) -> None:
    """Requirement: Templates like `/files/{name}.{ext}` and `/Products({id})` never crash the counter."""
    fmt = {"name": "format", "in": "path", "schema": {"enum": ["png", "jpg"]}}
    paths = {
        "/files/{name}.{ext}": {"get": {"parameters": [FULL]}},
        "/tiles/{z}/{x}/{y}.{format}": {"get": {"parameters": [fmt]}},
        "/Products({id})": {"get": {"parameters": [FULL]}},
    }
    counter = _counter(tmp_path, _document(paths))
    count = counter.count(
        [
            RecordedTest(JavaTest("s.A", "a"), Outcome.PASSED, 1.0, [_exchange("GET", "/files/a.txt?full=true")]),
            RecordedTest(JavaTest("s.A", "b"), Outcome.PASSED, 1.0, [_exchange("GET", "/tiles/1/2/3.png")]),
            RecordedTest(JavaTest("s.A", "c"), Outcome.PASSED, 1.0, [_exchange("GET", "/Products(5)?full=false")]),
        ]
    )
    assert _keys(CoverageSet.union(count.per_test.values())) == {
        "GET /files/{name}.{ext} query:full=true",
        "GET /tiles/{z}/{x}/{y}.{format} path:format=png",
        "GET /Products({id}) query:full=false",
    }
    assert count.unsplit == [] and count.note() is None


def test_a_path_the_counter_cannot_split_gives_no_item_and_a_note(tmp_path: Path) -> None:
    """Requirement: RESTCov's pattern reads a dot as any sign, the counter does not, and says so."""
    fmt = {"name": "ext", "in": "path", "schema": {"enum": ["txt"]}}
    counter = _counter(tmp_path, _document({"/files/{name}.{ext}": {"get": {"parameters": [fmt]}}}))
    test = RecordedTest(JavaTest("s.A", "a"), Outcome.PASSED, 1.0, [_exchange("GET", "/files/a-txt")])
    count = counter.count([test])
    assert count.per_test[test.test] == CoverageSet()
    assert count.unsplit == ["GET /files/{name}.{ext}"]
    assert "could not be read, such as GET /files/{name}.{ext}" in (count.note() or "")


def test_one_body_under_two_json_media_types_counts_its_values_once(tmp_path: Path) -> None:
    """Requirement: The documented total does not grow with the media types of a body."""
    schema = {"schema": {"properties": {"on": {"type": "boolean"}}}}
    body = {"content": {"application/json": schema, "application/merge-patch+json": schema, "text/json": schema}}
    counter = _counter(tmp_path, _document({"/a": {"patch": {"requestBody": body}}}))
    assert counter.documented == 2


def test_parameter_schemas_follow_all_of_and_any_of(tmp_path: Path) -> None:
    """Requirement: The two shapes FastAPI writes for an enum with a default and for `bool | None` count."""
    enum = {"allOf": [{"$ref": "#/components/schemas/S"}], "default": "sold"}
    status = {"name": "status", "in": "query", "schema": enum}
    flag = {"name": "flag", "in": "query", "schema": {"anyOf": [{"type": "boolean"}, {"type": "null"}]}}
    listed = {"type": "array", "items": {"oneOf": [{"enum": ["x"]}, {"enum": ["y"]}]}}
    tags = {"name": "tags", "in": "query", "schema": listed}
    one = {"name": "one", "in": "header", "schema": {"const": "only"}}
    maybe = {"name": "maybe", "in": "query", "schema": {"type": ["boolean", "null"]}}
    components = {"schemas": {"S": {"type": "string", "enum": ["available", "sold"]}}}
    document = _document({"/pets": {"get": {"parameters": [status, flag, tags, one, maybe]}}}, components=components)
    assert DomainReader(document).operations()["GET /pets"] == [
        ValueDomain("query", "status", ("available", "sold")),
        ValueDomain("query", "flag", (True, False)),
        ValueDomain("query", "tags", ("x", "y")),
        ValueDomain("header", "one", ("only",)),
        ValueDomain("query", "maybe", (True, False)),
    ]
    sent = _exchange("GET", "/pets?status=sold&flag=true&tags=y", b"", ("One", "only"))
    found = _counter(tmp_path, document).items([sent])
    assert _keys(found) == {
        "GET /pets query:status=sold",
        "GET /pets query:flag=true",
        "GET /pets query:tags=y",
        "GET /pets header:one=only",
    }


def test_a_header_list_ignores_the_space_after_a_comma(tmp_path: Path) -> None:
    header = {"name": "X-S", "in": "header", "schema": {"type": "array", "items": {"enum": ["sold", "pending"]}}}
    counter = _counter(tmp_path, _document({"/a": {"get": {"parameters": [header]}}}))
    found = counter.items([_exchange("GET", "/a", b"", ("X-S", "sold, pending"))])
    assert _keys(found) == {"GET /a header:x-s=sold", "GET /a header:x-s=pending"}


def _saved_recording(tmp_path: Path) -> tuple[Recording, RecordedTest]:
    recording = Recording(tmp_path / "rec")
    sent = _exchange("GET", "/v2/pet/findByStatus?status=sold")
    test = RecordedTest(JavaTest("s.A", "a"), Outcome.PASSED, 1.0, [sent])
    recording.save(test)
    (tmp_path / "spec.json").write_text(json.dumps(PETSTORE))
    recording.write_meta({"spec": str(tmp_path / "spec.json")})
    return recording, test


def test_a_saved_count_is_used_while_it_fits(tmp_path: Path) -> None:
    """Requirement: The count is read back only for the same tests, description and reader."""
    recording, test = _saved_recording(tmp_path)
    counter = ParameterValues.for_recording(recording)
    assert counter is not None and counter.saved(recording) is None
    count = counter.count(recording.records())
    counter.save(recording, count)
    assert sorted((recording.folder / "coverage").iterdir()) == [recording.folder / "coverage" / ParameterValues.FILE]
    assert counter.saved(recording) == count

    # Another reader version or another description makes the saved count useless.
    raw = json.loads((recording.folder / "coverage" / ParameterValues.FILE).read_text())
    (recording.folder / "coverage" / ParameterValues.FILE).write_text(json.dumps({**raw, "reader": 1}))
    assert counter.saved(recording) is None
    counter.save(recording, count)
    (tmp_path / "spec.json").write_text(json.dumps({**PETSTORE, "info": {"title": "changed"}}))
    changed = ParameterValues.for_recording(recording)
    assert changed is not None and changed.saved(recording) is None
    assert count.per_test[test.test] == CoverageSet(
        [CoverageItem(Criterion.PARAMETER_VALUE, "GET /pet/findByStatus query:status=sold")]
    )


def test_json_enum_items_keep_types_even_when_text_is_the_same(tmp_path: Path) -> None:
    values = [True, "true", '"true"', 1, "1", None, "null"]
    schema = {"properties": {"choice": {"enum": values}}}
    body = {"content": {"application/json": {"schema": schema}}}
    counter = _counter(tmp_path, _document({"/a": {"post": {"requestBody": body}}}))
    requests = [_exchange("POST", "/a", json.dumps({"choice": value}).encode()) for value in values]
    assert all(len(counter.items([request])) == 1 for request in requests)
    assert len(counter.items(requests)) == counter.documented == len(values)


def test_same_json_number_across_schemas_counts_once(tmp_path: Path) -> None:
    schema = {"properties": {"choice": {"anyOf": [{"const": 1}, {"const": 1.0}, {"const": True}]}}}
    body = {"content": {"application/json": {"schema": schema}}}
    counter = _counter(tmp_path, _document({"/a": {"post": {"requestBody": body}}}))
    assert counter.documented == 2
    assert len(counter.items([_exchange("POST", "/a", b'{"choice": 1}')])) == 1
