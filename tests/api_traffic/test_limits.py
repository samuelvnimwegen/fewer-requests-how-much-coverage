from pathlib import Path
from typing import Any

from lesstests.api_traffic.api_specification import Operation
from lesstests.api_traffic.parameter_constraints import ApiLimits, Limits

SWAGGER: dict[str, Any] = {
    "swagger": "2.0",
    "basePath": "/v2",
    "parameters": {"page": {"in": "query", "name": "page", "type": "integer", "minimum": 0}},
    "paths": {
        "/store/order/{orderId}": {
            "parameters": [{"$ref": "#/parameters/page"}],
            "get": {
                "parameters": [
                    {"in": "path", "name": "orderId", "required": True, "type": "integer", "minimum": 1, "maximum": 10}
                ]
            },
        },
        "/pet/findByStatus": {
            "get": {
                "parameters": [
                    {
                        "in": "query",
                        "name": "status",
                        "required": True,
                        "type": "array",
                        "items": {"type": "string", "enum": ["available", "pending", "sold"]},
                    }
                ]
            }
        },
        "/pet": {"post": {"parameters": [{"in": "body", "name": "body", "schema": {"$ref": "#/definitions/Pet"}}]}},
        "/user/createWithList": {
            "post": {
                "parameters": [
                    {
                        "in": "body",
                        "name": "body",
                        "schema": {"type": "array", "items": {"$ref": "#/definitions/User"}},
                    }
                ]
            }
        },
    },
    "definitions": {
        "Category": {"type": "object", "properties": {"id": {"type": "integer"}}},
        "Pet": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 30},
                "category": {"$ref": "#/definitions/Category"},
                "status": {"type": "string", "enum": ["available", "sold"]},
            },
        },
        "User": {"type": "object", "properties": {"username": {"type": "string", "maxLength": 8}}},
    },
}

OPENAPI: dict[str, Any] = {
    "openapi": "3.1.0",
    "components": {
        "schemas": {
            "Status": {"type": "string", "enum": ["booked", "paid"]},
            "Base": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer", "minimum": 1}}},
            "Booking": {
                "allOf": [
                    {"$ref": "#/components/schemas/Base"},
                    {"properties": {"price": {"type": ["number", "null"], "exclusiveMinimum": 0, "maximum": 99.5}}},
                ]
            },
        }
    },
    "paths": {
        "/booking": {
            "post": {
                "parameters": [
                    {"in": "query", "name": "nights", "schema": {"type": "integer", "exclusiveMaximum": 30}},
                    {"in": "header", "name": "X-Api-Key", "schema": {"type": "string", "minLength": 8}},
                ],
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Booking"}}},
                },
            }
        },
        "/bookings": {
            "get": {
                "parameters": [
                    {
                        "in": "query",
                        "name": "status",
                        "schema": {"type": "array", "items": {"$ref": "#/components/schemas/Status"}},
                    }
                ]
            },
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "states": {"type": "array", "items": {"$ref": "#/components/schemas/Status"}}
                                },
                            }
                        }
                    }
                }
            },
        },
    },
}


def _operation(method: str, path: str) -> Operation:
    return Operation(method, path, frozenset())


def test_a_swagger_parameter_carries_its_limits_itself() -> None:
    limits = ApiLimits(SWAGGER)
    order = _operation("GET", "/store/order/{orderId}")
    assert limits.parameter(order, "path", "orderId") == Limits("integer", lowest=1, highest=10, required=True)
    assert limits.parameter(order, "query", "page") == Limits("integer", lowest=0)
    assert limits.parameter(order, "query", "missing") is None
    assert limits.parameter(_operation("GET", "/unknown"), "query", "page") is None


def test_a_list_parameter_gives_the_limits_of_its_items() -> None:
    found = ApiLimits(SWAGGER).parameter(_operation("GET", "/pet/findByStatus"), "query", "status")
    assert found == Limits("string", listed=("available", "pending", "sold"), required=True)
    assert found is not None and found.bounded


def test_a_list_gives_the_limits_of_items_behind_a_reference() -> None:
    limits = ApiLimits(OPENAPI)
    listed = Limits("string", listed=("booked", "paid"))
    assert limits.parameter(_operation("GET", "/bookings"), "query", "status") == listed
    assert limits.field(_operation("POST", "/bookings"), ("states",)) == listed
    assert limits.field(_operation("POST", "/bookings"), ("states", 0)) == listed


def test_body_fields_follow_references_objects_and_lists() -> None:
    limits = ApiLimits(SWAGGER)
    pet = _operation("POST", "/pet")
    assert limits.field(pet, ("name",)) == Limits("string", shortest=1, longest=30, required=True)
    assert limits.field(pet, ("status",)) == Limits("string", listed=("available", "sold"))
    assert limits.field(pet, ("category", "id")) == Limits("integer")
    assert limits.field(pet, ("made", "up")) is None
    users = _operation("POST", "/user/createWithList")
    assert limits.field(users, (3, "username")) == Limits("string", longest=8)
    assert limits.field(_operation("GET", "/pet/findByStatus"), ("name",)) is None


def test_openapi_3_reads_schemas_all_of_and_exclusive_limits() -> None:
    limits = ApiLimits(OPENAPI)
    booking = _operation("POST", "/booking")

    # An exclusive limit of an integer moves one step inside. For a number it stays where it is.
    assert limits.parameter(booking, "query", "nights") == Limits("integer", highest=29)
    assert limits.field(booking, ("id",)) == Limits("integer", lowest=1, required=True)
    assert limits.field(booking, ("price",)) == Limits("number", lowest=0, highest=99.5, open_low=True)


def test_a_header_parameter_is_found_whatever_its_case() -> None:
    limits = ApiLimits(OPENAPI)
    booking = _operation("POST", "/booking")
    assert limits.parameter(booking, "header", "x-api-key") == Limits("string", shortest=8)
    assert limits.parameter(booking, "query", "Nights") is None


def test_a_value_without_any_limit_is_not_bounded() -> None:
    assert not Limits("string").bounded
    assert Limits("string", shortest=0).bounded


def test_integer_limits_round_inwards_and_keep_the_stricter_bound() -> None:
    assert Limits.of({"type": "integer", "minimum": 1.5, "maximum": -1.5}).lowest == 2
    assert Limits.of({"type": "integer", "maximum": -1.5}).highest == -2
    assert Limits.of({"type": "integer", "minimum": 7, "exclusiveMinimum": 1}).lowest == 7
    assert Limits.of({"type": "integer", "maximum": -1.5, "exclusiveMaximum": True}).highest == -2


def _field(schema: Any, **extra: Any) -> Limits | None:
    body = {"content": {"application/json": {"schema": schema}}}
    doc = {"openapi": "3.1.0", "paths": {"/": {"post": {"requestBody": body}}}, **extra}
    return ApiLimits(doc).field(_operation("POST", "/"), ("value",))


def test_all_of_combines_repeated_fields_and_ref_siblings() -> None:
    schema = {
        "allOf": [
            {"required": ["value"], "properties": {"value": {"type": "integer", "minimum": 5}}},
            {"properties": {"value": {"$ref": "#/defs/a~1b", "maximum": 9}}},
        ]
    }
    assert _field(schema, defs={"a/b": {"type": "number", "minimum": 1}}) == Limits("integer", 5, 9, required=True)


def test_an_unknown_constraint_does_not_turn_into_an_unbounded_value() -> None:
    for schema in [{"$ref": "#/missing"}, {"$ref": "elsewhere.json"}, {"oneOf": [{}, {}]}, {"anyOf": [{}]}]:
        found = _field(schema)
        assert found and found.skip
    cyclic = {"allOf": [{"$ref": "#/defs/self"}]}
    found = _field(cyclic, defs={"self": cyclic})
    assert found and found.skip
    assert Limits.of({"type": "string", "pattern": "^a"}).skip
    assert Limits.of({"type": "string", "format": "uuid"}).skip


def test_defaults_do_not_constrain_values_and_enum_intersection_is_typed() -> None:
    assert Limits.of({"type": "integer", "default": 12}) == Limits("integer")
    assert Limits.of({"type": "integer", "enum": [True, 1, None], "const": 1}).listed == (1,)
    assert Limits.of({"type": "string", "nullable": True, "enum": [None]}).skip
    assert Limits.of({"type": "integer", "enum": [True], "const": 1}).skip


def test_a_number_that_loses_precision_on_load_is_skipped(tmp_path: Path) -> None:
    for suffix in ("json", "yaml"):
        file = tmp_path / f"spec.{suffix}"
        file.write_text(
            '{"paths": {"/": {"get": {"parameters": [{"name": "x", "in": "query", '
            '"schema": {"type": "number", "minimum": 1.00000000000000001}}]}}}}'
        )
        found = ApiLimits.load(file).parameter(_operation("GET", "/"), "query", "x")
        assert found and found.skip
