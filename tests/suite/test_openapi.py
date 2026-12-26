import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.select.selection import CoverBudget
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker


def _recording(*targets: str) -> SuiteRecording:
    calls = []
    for index, target in enumerate(targets):
        method, path = target.split(" ", 1)
        calls.append(Call(str(index), method, path, 200))
    tests = [call.test for call in calls]
    return SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls)


def _reduce(tmp_path: Path, recording: SuiteRecording, doc: str, *extra: str) -> dict:
    recording.save(tmp_path / "suite.jsonl")
    path = tmp_path / ("api.json" if doc.startswith("{") else "api.yaml")
    path.write_text(doc)
    cli.main(
        ["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path), "--openapi", str(path), *extra]
    )
    return json.loads((tmp_path / "reduction.json").read_text())


def test_reduce_uses_yaml_and_reports_call_numbers_without_request_data(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = _recording(
        "GET /v2/pets/alice",
        "GET /v2/pets/bob",
        "GET /v2/pets/findByStatus",
        "POST /v2/pets/alice",
        "GET /v20/pets/alice",
        "GET /v2/pets/alice/",
        "GET /v2/missing?private=hidden",
    )
    doc = """
swagger: "2.0"
basePath: /v2/
paths:
  /pets/{id}:
    get: {}
  /pets/findByStatus:
    get: {}
"""
    assert len(SuitePicker(recording).pick(CoverBudget()).tests) == 7
    summary = _reduce(tmp_path, recording, doc)
    assert summary["picks"]["cover"]["tests"] == 6
    assert summary["routes"]["openapi_calls"] == [1, 2, 3]
    assert summary["routes"]["learned_calls"] == [4, 5, 6, 7]
    output = capsys.readouterr().out
    assert "3 calls from OpenAPI" in output and "4 calls from the guess" in output
    assert "1 to 3" in output and "4 to 7" in output
    assert "host" in output and "hidden" not in output + json.dumps(summary)


def test_openapi_preserves_segments_and_literal_text(tmp_path: Path) -> None:
    rec = _recording(
        "GET /v1/a%2Fb",
        "GET /v1/a/b",
        "GET /v1//",
        "GET /v1/abc/",
        "GET /v1/xx..yy.json",
        "GET /v1/aa..bb.json",
        "GET /v1/mmXXnn.json",
        "GET /v1/..nn.json",
        "GET /v1/f%69xed+",
        "POST /v1/fixed+",
        "GET /v1/aa..bbXjson",
        "GET /v1/ab..cd.json//",
        "GET /v1/a%2fb/",
    )
    doc = json.dumps(
        {
            "openapi": "3.1.0",
            "servers": [{"url": "https://pets.example/v1"}],
            "paths": {
                "/{id}": {"post": {}},
                "/{id}/": {"get": {}},
                "/{left}..{right}.json": {"get": {}},
                "/fixed+": {"get": {}},
                "/a%2Fb": {"get": {}},
            },
        }
    )
    summary = _reduce(tmp_path, rec, doc)
    assert summary["routes"]["openapi_calls"] == [1, 4, 5, 6, 9, 13]
    assert summary["routes"]["learned_calls"] == [2, 3, 7, 8, 10, 11, 12]
    assert summary["picks"]["cover"]["tests"] == 11


def test_a_variable_can_contain_an_encoded_slash_but_no_separator(tmp_path: Path) -> None:
    rec = _recording("GET /a%2Fb", "GET /a/b", "GET /a%252fb", "GET /", "GET //a")
    doc = json.dumps({"openapi": "3.0.0", "paths": {"/{id}": {"get": {}}}})
    summary = _reduce(tmp_path, rec, doc)
    assert summary["routes"]["openapi_calls"] == [1, 3]
    assert summary["picks"]["cover"]["tests"] == 4


def test_absolute_urls_keep_services_separate_even_with_identical_guesses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rec = _recording(
        "GET https://a.example/pets/1",
        "GET https://a.example:443/pets/2",
        "GET https://b.example/pets/1",
        "GET http://a.example/pets/1",
        "GET /pets/1",
    )
    doc = json.dumps(
        {"openapi": "3.0.0", "servers": [{"url": "https://A.example"}], "paths": {"/pets/{id}": {"get": {}}}}
    )
    summary = _reduce(tmp_path, rec, doc)
    assert summary["routes"]["openapi_calls"] == [1, 2, 5]
    assert "3 calls from OpenAPI (1 to 2, 5)" in capsys.readouterr().out
    assert summary["routes"]["learned_calls"] == [3, 4]
    assert summary["routes"]["unchecked_host"] == 1
    assert summary["picks"]["cover"]["tests"] == 4
    assert "example" not in json.dumps(summary)


def test_a_document_without_a_host_can_match_one_origin(tmp_path: Path) -> None:
    rec = _recording("GET https://a.example/pets/1")
    doc = json.dumps({"swagger": "2.0", "paths": {"/pets/{id}": {"get": {}}}})
    routes = _reduce(tmp_path, rec, doc)["routes"]
    assert routes["openapi_calls"] == [1]
    assert routes["unchecked_host"] == 1


def test_no_host_cannot_choose_between_two_services(tmp_path: Path) -> None:
    rec = _recording("GET https://a.example/pets/1", "GET https://b.example/pets/2")
    doc = json.dumps({"swagger": "2.0", "paths": {"/pets/{id}": {"get": {}}}})
    summary = _reduce(tmp_path, rec, doc)
    assert summary["routes"]["learned_calls"] == [1, 2]
    assert summary["picks"]["cover"]["tests"] == 2


def test_base_path_override_does_not_relax_the_host(tmp_path: Path) -> None:
    rec = _recording(
        "GET https://pets.example/api/pets", "GET https://other.example/api/pets", "GET /old/pets", "GET /pets"
    )
    doc = json.dumps({"swagger": "2.0", "basePath": "/old", "host": "pets.example", "paths": {"/pets": {"get": {}}}})
    assert _reduce(tmp_path, rec, doc, "--base-path", "/api")["routes"]["openapi_calls"] == [1]


@pytest.mark.parametrize(
    "doc",
    [
        "[]",
        "openapi: [",
        '{"swagger":"1.2","paths":{"/x":{"get":{}}}}',
        "{}",
        "swagger: '1.2'\npaths: {}",
        '{"openapi":"3.0.0","paths":[]}',
        '{"openapi":"3.0.0","paths":{"/x":{"get":{}}},"servers":[1]}',
    ],
)
def test_bad_description_stops_before_writing(tmp_path: Path, doc: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        _reduce(tmp_path, _recording("GET /x"), doc)
    assert "--openapi" in capsys.readouterr().err
    assert not (tmp_path / "reduction.json").exists()


def test_unknown_method_at_a_fixed_path_cannot_merge_with_a_documented_id(tmp_path: Path) -> None:
    rec = _recording("GET /pets/1", "GET /pets/2")
    doc = json.dumps({"openapi": "3.1.0", "paths": {"/pets/{id}": {"get": {}}, "/pets/2": {"post": {}}}})
    summary = _reduce(tmp_path, rec, doc)
    assert summary["routes"]["learned_calls"] == [2]
    assert summary["picks"]["cover"]["tests"] == 2


def test_server_defaults_overrides_and_ambiguous_routes(tmp_path: Path) -> None:
    rec = _recording("GET /v1/foo", "GET /v2/foo", "GET /v3/foo", "POST /v4/foo", "GET /v4/foo", "GET /v1/bar/bar")
    doc = json.dumps(
        {
            "openapi": "3.0.0",
            "servers": [{"url": "/{version}", "variables": {"version": {"default": "v1"}}}],
            "paths": {
                "/foo": {"servers": [{"url": "/v2"}, {"url": "/v3"}], "get": {}, "post": {"servers": [{"url": "/v4"}]}},
                "/bar/{id}": {"get": {}},
                "/{id}/bar": {"get": {}},
            },
        }
    )
    summary = _reduce(tmp_path, rec, doc)
    assert summary["routes"]["openapi_calls"] == [2, 3, 4]
    assert summary["routes"]["learned_calls"] == [1, 5, 6]


def test_base_path_requires_a_description(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _recording("GET /x").save(tmp_path / "suite.jsonl")
    with pytest.raises(SystemExit):
        cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path), "--base-path", "/v1"])
    assert "--base-path needs --openapi" in capsys.readouterr().err


def test_documented_calls_include_tests_outside_the_pool(tmp_path: Path) -> None:
    rec = _recording("GET /v2/cats/tabby", "GET /v2/cats/sam", "GET /v2/cats/max")
    rec.outcomes["1"] = "failed"
    doc = json.dumps({"swagger": "2.0", "basePath": "/v2", "paths": {"/cats/{name}": {"get": {}}}})
    summary = _reduce(tmp_path, rec, doc)
    assert summary["pool_requests"] == 2
    assert summary["routes"]["openapi_calls"] == [1, 2, 3]
    assert summary["routes"]["learned_calls"] == []
    assert summary["picks"]["cover"]["tests"] == 1


def test_common_prefix_does_not_make_each_call_scan_every_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite import openapi

    paths = {f"/v1/set{i}/{{id}}": {"get": {}} for i in range(100)}
    path = tmp_path / "api.json"
    path.write_text(json.dumps({"openapi": "3.0.3", "paths": paths}))
    recording = _recording("GET /v1/set%399/42", "GET /v1/unknown/42", "GET /v1/set1")
    matches = openapi._matches
    checks = 0

    def counted(literals: tuple[str, ...], value: str) -> bool:
        nonlocal checks
        checks += 1
        return matches(literals, value)

    monkeypatch.setattr(openapi, "_matches", counted)
    routes = openapi.OpenApiRoutes.load(path, recording.calls)
    assert routes.openapi_calls == [1]
    assert routes.operation(recording.calls[0]) == "GET /v1/set99/{id}"
    assert checks <= 8


@pytest.mark.parametrize("reverse", [False, True])
def test_same_template_with_distinct_methods_uses_the_matching_declaration(tmp_path: Path, reverse: bool) -> None:
    from lesstests.suite.openapi import OpenApiRoutes

    paths = {
        "/deployments/{idOrUrl}": {"get": {}},
        "/deployments/{id}": {"delete": {}},
        "/deployments/{name}": {"patch": {}},
        "/deployments/search": {"post": {}},
    }
    doc = {"openapi": "3.1.0", "paths": dict(reversed(paths.items())) if reverse else paths}
    path = tmp_path / "api.json"
    path.write_text(json.dumps(doc))
    rec = _recording("GET /deployments/a", "DELETE /deployments/b", "PATCH /deployments/c", "GET /deployments/search")
    for sources in (False, True):
        routes = OpenApiRoutes.load(path, rec.calls, with_sources=sources)
        assert routes.openapi_calls == [1, 2, 3]
        assert routes.learned_calls == [4]
        names = ["GET /deployments/{idOrUrl}", "DELETE /deployments/{id}", "PATCH /deployments/{name}"]
        assert [routes.operation(c) for c in rec.calls[:3]] == names
        if sources:
            assert list(routes.matched.values()) == names


def test_multiple_candidates_for_this_method_or_other_tied_shapes_still_use_the_guess(tmp_path: Path) -> None:
    paths = {
        "/pets/{id}": {"get": {}},
        "/pets/{number}": {"delete": {}},
        "/pets/{name}": {"get": {}},
        "/bin/{path}": {"get": {}},
        "/{kind}/bin": {"delete": {}},
    }
    rec = _recording("GET /pets/alpha", "DELETE /pets/alpha", "GET /bin/bin", "PATCH /pets/alpha")
    summary = _reduce(tmp_path, rec, json.dumps({"openapi": "3.1.0", "paths": paths}))
    assert summary["routes"]["openapi_calls"] == [2]
    assert summary["routes"]["learned_calls"] == [1, 3, 4]


def test_description_made_only_of_path_references_needs_inline_definitions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = "openapi: 3.1.0\npaths:\n  /pets:\n    $ref: definitions.yaml#/pets\n"
    with pytest.raises(SystemExit):
        _reduce(tmp_path, _recording("GET /pets"), doc)
    assert "Inline referenced path" in capsys.readouterr().err
    assert not (tmp_path / "reduction.json").exists()
