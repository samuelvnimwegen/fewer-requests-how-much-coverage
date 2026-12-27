import json
from pathlib import Path

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.values import ParameterValues


def _counter(tmp_path: Path, fields: dict[str, object], *media: str) -> ParameterValues:
    schema = {"type": "object", "properties": fields}
    body = {"content": {kind: {"schema": schema} for kind in media or ("application/json",)}}
    spec = {"openapi": "3.1.0", "paths": {"/pets": {"post": {"requestBody": body}}}}
    path = tmp_path / "api.json"
    path.write_text(json.dumps(spec))
    return ParameterValues.load(path)


def _sent(counter: ParameterValues, body: object) -> set[str]:
    headers = Headers((("Content-Type", "application/json"),))
    request = HttpRequest("POST", "/pets", headers, Body(json.dumps(body).encode()))
    exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
    return {item.key for item in counter.items([exchange]).items}


def test_literal_keys_do_not_cover_other_paths(tmp_path: Path) -> None:
    enum = {"enum": ["cat"]}
    fields = {
        "a.b": enum,
        "a": {"properties": {"b": enum}},
        "x[]": enum,
        "x": {"items": enum},
        "": enum,
        "a\\.b": enum,
    }
    counter = _counter(tmp_path, fields)
    inputs = [{"a.b": "cat"}, {"a": {"b": "cat"}}, {"x[]": "cat"}, {"x": ["cat"]}, {"": "cat"}, {"a\\.b": "cat"}]
    covered = [_sent(counter, body) for body in inputs]
    assert all(len(items) == 1 for items in covered)
    assert len(set.union(*covered)) == counter.documented == len(inputs)
    assert not _sent(counter, "cat")


def test_a_dotted_key_does_not_cover_a_missing_nested_field(tmp_path: Path) -> None:
    counter = _counter(tmp_path, {"a": {"properties": {"b": {"enum": ["cat"]}}}})
    assert not _sent(counter, {"a.b": "cat"})
    assert _sent(counter, {"a": {"b": "cat"}}) == {"POST /pets body:a.b=cat"}


def test_equal_sign_does_not_move_from_name_to_value(tmp_path: Path) -> None:
    counter = _counter(tmp_path, {"a=b": {"enum": ["cat"]}, "a": {"enum": ["b=cat"]}})
    assert len(_sent(counter, {"a=b": "cat", "a": "b=cat"})) == counter.documented == 2


def test_a_repeated_media_schema_counts_each_item_once(tmp_path: Path) -> None:
    counter = _counter(tmp_path, {"v": {"enum": ["cat"]}}, "application/json", "application/vnd.pet+json")
    assert len(_sent(counter, {"v": "cat"})) == counter.documented == 1


def test_a_literal_form_key_keeps_its_spelling(tmp_path: Path) -> None:
    counter = _counter(tmp_path, {"a.b": {"enum": ["cat"]}}, "application/x-www-form-urlencoded")
    headers = Headers((("Content-Type", "application/x-www-form-urlencoded"),))
    request = HttpRequest("POST", "/pets", headers, Body(b"a.b=cat"))
    exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
    assert {item.key for item in counter.items([exchange]).items} == {"POST /pets form:a.b=cat"}


def test_an_encoded_query_name_keeps_its_equal_sign(tmp_path: Path) -> None:
    params = [
        {"in": "query", "name": name, "schema": {"enum": [value]}}
        for name, value in (("x=y", "cat"), ("x", "y=cat"), ('"x=y"', "cat"))
    ]
    spec = {"openapi": "3.1.0", "paths": {"/pets": {"get": {"parameters": params}}}}
    path = tmp_path / "api.json"
    path.write_text(json.dumps(spec))
    counter = ParameterValues.load(path)
    request = HttpRequest("GET", "/pets?x%3Dy=cat&x=y%3Dcat&%22x%3Dy%22=cat", Headers(), Body())
    exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
    assert len(counter.items([exchange])) == counter.documented == 3
