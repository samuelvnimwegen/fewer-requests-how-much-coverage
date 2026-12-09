import gzip
import json
from pathlib import Path

import pytest

from lesstests.http.api import ApiDescription
from lesstests.http.contract import Contract, Key, Param, Schemas, Sent
from lesstests.http.exchange import Body, Headers, HttpRequest

SWAGGER = {
    "swagger": "2.0",
    "basePath": "/v2",
    "securityDefinitions": {
        "api_key": {"type": "apiKey", "name": "api_key", "in": "header"},
        "auth": {"type": "oauth2", "flow": "implicit"},
    },
    "parameters": {"shared": {"in": "query", "name": "limit", "type": "integer", "required": True}},
    "definitions": {"Pet": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}},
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
                        "collectionFormat": "multi",
                    },
                    {"in": "query", "name": "tags", "type": "array", "items": {"enum": ["a", 1]}},
                    {"$ref": "#/parameters/shared"},
                ],
                "security": [{"auth": ["read"]}, {"api_key": []}],
                "responses": {"200": {"schema": {"type": "array", "items": {"$ref": "#/definitions/Pet"}}}, "400": {}},
            }
        },
        "/pet/{petId}": {
            "parameters": [{"in": "path", "name": "petId", "type": "integer"}],
            "post": {
                "parameters": [
                    {"in": "body", "name": "body", "required": True, "schema": {"$ref": "#/definitions/Pet"}}
                ],
                "responses": {"default": {}},
            },
        },
    },
}

OPENAPI = {
    "openapi": "3.0.1",
    "servers": [{"url": "http://localhost:5001/api"}],
    "security": [{"bearer": []}],
    "components": {
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}, "cookie": {"$ref": "#/x/cookie"}},
        "requestBodies": {"Login": {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}}},
    },
    "x": {"cookie": {"type": "apiKey", "in": "cookie", "name": "session"}},
    "paths": {
        "/login": {
            "post": {
                "security": [],
                "requestBody": {"$ref": "#/components/requestBodies/Login"},
                "responses": {
                    "2XX": {
                        "content": {
                            "text/plain": {"schema": {"type": "string"}},
                            "application/json": {"schema": {"type": "object"}},
                        }
                    }
                },
            }
        },
        "/books": {
            "get": {
                "parameters": [
                    {"in": "query", "name": "kind", "schema": {"type": "array", "items": {"enum": ["a", "b"]}}},
                    {"in": "query", "name": "csv", "explode": False, "schema": {"type": "array", "items": {}}},
                    {"in": "header", "name": "X-Mode", "required": True, "schema": {"enum": ["fast"]}},
                ],
                "responses": {"200": {"content": {"text/html": {"schema": {"type": "string"}}}}},
            },
            "put": {"security": [{"cookie": []}, {}], "responses": {"204": {}}},
        },
    },
}


def _api(tmp_path: Path, document: dict[str, object]) -> ApiDescription:
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(document))
    return ApiDescription.load(path)


def _contract(api: ApiDescription, method: str, target: str) -> Contract:
    operation = api.match(method, target)
    assert operation is not None
    return operation.contract


def test_a_swagger_operation_lists_its_statuses_parameters_keys_and_answers(tmp_path: Path) -> None:
    """Requirement: Swagger 2 types live on the parameter, and every scheme but apiKey uses Authorization."""
    contract = _contract(_api(tmp_path, SWAGGER), "GET", "/v2/pet/findByStatus")
    assert contract.statuses == {"200", "400"}
    assert contract.parameters == (
        Param("query", "status", True, ("available", "sold"), False),
        Param("query", "tags", False, ("a", "1"), True),
        Param("query", "limit", True),
    )
    assert contract.keys == ((Key("header", "Authorization"),), (Key("header", "api_key"),))
    assert contract.answers["200"]["items"] == {"$ref": "#/definitions/Pet"}
    assert contract.answers["400"] is None


def test_a_swagger_body_parameter_is_required_and_gives_the_body_schema(tmp_path: Path) -> None:
    contract = _contract(_api(tmp_path, SWAGGER), "POST", "/v2/pet/5")
    assert contract.parameters == (Param("path", "petId", True), Param("body", "body", True))
    assert contract.body == {"$ref": "#/definitions/Pet"}
    assert contract.keys == () and contract.listed(418) == "default"


def test_an_openapi_operation_reads_its_body_media_and_the_top_level_security(tmp_path: Path) -> None:
    """Requirement: OpenAPI 3 keeps types in the schema, and an empty security list opens the operation."""
    api = _api(tmp_path, OPENAPI)
    login = _contract(api, "POST", "/api/login")
    assert login.parameters == (Param("body", "body", True),)
    assert login.body == {"type": "object"} and login.keys == ()
    assert login.answers["2XX"] == {"type": "object"}
    assert (login.listed(201), login.listed(404)) == ("2XX", None)

    books = _contract(api, "GET", "/api/books")
    assert books.parameters == (
        Param("query", "kind", False, ("a", "b"), False),
        Param("query", "csv", False, (), True),
        Param("header", "X-Mode", True, ("fast",), False),
    )
    assert books.keys == ((Key("header", "Authorization"),),)
    assert books.answers["200"] == {"type": "string"}
    assert _contract(api, "PUT", "/api/books").keys == ((Key("cookie", "session"),), ())


def test_a_request_gives_its_query_path_headers_and_json_body() -> None:
    headers = Headers((("Content-Encoding", "gzip"), ("X-Mode", "fast")))
    body = Body(gzip.compress(b'{"name": "rex"}'))
    sent = Sent.of(HttpRequest("POST", "/pet/rex%20one?a=1&a=2&b=", headers, body), "/pet/{petId}", "/pet/rex%20one")
    assert sent.query == {"a": ["1", "2"], "b": [""]}
    assert sent.path == {"petId": "rex one"}
    assert sent.body == {"name": "rex"} and sent.has_body


def test_a_parameter_reads_the_values_a_request_sent() -> None:
    """Requirement: A missing parameter gives None, and a form field always counts as sent."""
    request = HttpRequest("GET", "/x?list=a,b&one=a,b", Headers((("x-mode", "fast"),)), Body())
    sent = Sent.of(request, "/x", "/x")
    assert Param("query", "list", split=True).values(sent) == ["a", "b"]
    assert Param("query", "one").values(sent) == ["a,b"]
    assert Param("query", "none").values(sent) is None
    assert Param("header", "X-Mode").values(sent) == ["fast"]
    assert Param("body", "body").values(sent) is None
    assert Param("formData", "file").values(sent) == []


@pytest.mark.parametrize(
    ("key", "headers", "target", "sent"),
    [
        (Key("header", "api_key"), (("API_KEY", "x"),), "/x", True),
        (Key("header", "Authorization"), (), "/x", False),
        (Key("query", "token"), (), "/x?token=", True),
        (Key("cookie", "session"), (("Cookie", "a=1; session=2"),), "/x", True),
        (Key("cookie", "session"), (("Cookie", "mysession=2"),), "/x", False),
    ],
)
def test_a_key_counts_when_the_request_carries_it(
    key: Key, headers: tuple[tuple[str, str], ...], target: str, sent: bool
) -> None:
    assert key.sent(Sent.of(HttpRequest("GET", target, Headers(headers), Body()), "/x", "/x")) is sent


@pytest.mark.parametrize(
    ("value", "schema", "faults"),
    [
        ({"name": "rex", "extra": 1}, {"$ref": "#/definitions/Pet"}, []),
        ({"extra": 1}, {"$ref": "#/definitions/Pet"}, ["shape"]),
        ({"name": 5}, {"$ref": "#/definitions/Pet"}, ["shape"]),
        ([{"name": "a"}, {}], {"type": "array", "items": {"$ref": "#/definitions/Pet"}}, ["shape"]),
        ("sold", {"type": "string", "enum": ["available"]}, ["listed"]),
        (None, {"type": "string"}, ["shape"]),
        (None, {"type": "string", "nullable": True}, []),
        (True, {"type": "integer"}, ["shape"]),
        (3.0, {"type": "integer"}, []),
        (3, {"type": ["number", "null"]}, []),
        ({"a": 1}, {"type": "object", "additionalProperties": False}, ["shape"]),
        ({"a": 1}, {"additionalProperties": {"type": "string"}}, ["shape"]),
        ("ab", {"minLength": 3}, ["shape"]),
        (11, {"maximum": 10}, ["shape"]),
        (1, {"allOf": [{"type": "integer"}, {"minimum": 2}]}, ["shape"]),
        (1, {"anyOf": [{"type": "string"}, {"type": "integer"}]}, []),
        (1.5, {"oneOf": [{"type": "string"}, {"type": "integer"}]}, ["shape"]),
        ("x", {"$ref": "#/nowhere"}, []),
    ],
)
def test_a_value_is_checked_against_its_schema(value: object, schema: dict[str, object], faults: list[str]) -> None:
    assert list(Schemas(SWAGGER).faults(value, schema)) == faults


def test_a_schema_that_refers_to_itself_stops_at_the_depth_limit() -> None:
    document = {"node": {"type": "object", "properties": {"next": {"$ref": "#/node"}}}}
    value: dict[str, object] = {}
    for _ in range(100):
        value = {"next": value}
    assert list(Schemas(document).faults(value, {"$ref": "#/node"})) == []
