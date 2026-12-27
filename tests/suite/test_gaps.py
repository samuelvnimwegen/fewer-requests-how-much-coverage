import json
import stat
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.suite.layout import Call, SuiteRecording


def run_gaps(tmp_path: Path, doc: str, calls: list[Call], *extra: str) -> Path:
    outcomes = {"green": "passed", "red": "failed", "grey": "skipped"}
    recording = tmp_path / "suite.jsonl"
    SuiteRecording(list(outcomes), outcomes, calls, 3).save(recording)
    spec = tmp_path / "api.yaml"
    spec.write_text(doc)
    main(["gaps", "--recording", str(recording), "--openapi", str(spec), *extra])
    return tmp_path / "gaps.json"


def test_method_status_query_and_privacy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    doc = """
openapi: 3.1.0
paths:
  /cats/{id}:
    parameters:
      - {in: query, name: optional, required: false}
      - {in: header, name: ignored}
    get:
      parameters:
        - {in: query, name: optional}
        - {$ref: '#/components/parameters/filters~1q'}
        - {in: query, name: missing}
      responses: {200: {}, '404': {}, 4XX: {}, default: {}, x-info: {}}
    post:
      responses: {201: {}}
  /old:
    get:
      deprecated: true
      responses: {200: {}}
components:
  parameters:
    filters/q: {name: q, in: query}
"""
    calls = [
        Call("red", "GET", "/cats/one?optional=private", 200),
        Call("green", "GET", "/cats/secret?optional=&optional=private&Q=x", 200, b"secret", b"secret"),
        Call("green", "GET", "/cats/one", 404),
        Call("red", "GET", "/cats/two?q=x", 409),
        Call("grey", "GET", "/cats/three?q=x", 403),
        Call("red", "POST", "/cats/a%2Fb", 409),
        Call("grey", "POST", "/cats/two", 201),
        Call("green", "PUT", "/elsewhere?hidden=x", 501),
    ]
    output = run_gaps(tmp_path, doc, calls)
    content = output.read_text()
    report = json.loads(content)
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert report["operation"] == {
        "documented": 3,
        "passed": 1,
        "only_nonpassing": [{"operation": "POST /cats/{id}", "outcomes": ["failed", "skipped"]}],
        "never": [{"operation": "GET /old"}],
    }
    assert report["status"] == {
        "documented": 6,
        "passed": 2,
        "only_nonpassing": [
            {"operation": "GET /cats/{id}", "status": "4XX", "outcomes": ["failed", "skipped"]},
            {"operation": "POST /cats/{id}", "status": "201", "outcomes": ["skipped"]},
        ],
        "never": [
            {"operation": "GET /cats/{id}", "status": "default"},
            {"operation": "GET /old", "status": "200"},
        ],
    }
    assert report["query"] == {
        "documented": 4,
        "passed": 1,
        "only_nonpassing": [{"operation": "GET /cats/{id}", "query": "q", "outcomes": ["failed", "skipped"]}],
        "never": [
            {"operation": "GET /cats/{id}", "query": "missing"},
            {"operation": "POST /cats/{id}", "query": "optional"},
        ],
    }
    assert report["undocumented_status"] == [
        {"call": 6, "outcome": "failed", "operation": "POST /cats/{id}", "status": 409}
    ]
    assert report["unmatched"] == [{"call": 8, "outcome": "passed", "status": 501}]
    assert report["unowned"] == 3 and report["unchecked_host"] == 7
    printed = capsys.readouterr().out
    assert "operation | 3 | 1 | 1 | 1" in printed
    assert "status | 6 | 2 | 2 | 2" in printed
    assert "query | 4 | 1 | 1 | 2" in printed
    for private in ("optional", "/cats/", "green", "red", "grey", "elsewhere", "hidden", "secret"):
        assert private not in printed.split("Details in")[0].split("Ignored")[0]
    for private in ("elsewhere", "private", "secret", "hidden", "green", "grey"):
        assert private not in content


def test_swagger_default_and_override(tmp_path: Path) -> None:
    out = tmp_path / "custom.json"
    default = run_gaps(
        tmp_path,
        """
swagger: '2.0'
basePath: /old
parameters:
  Page: {in: query, name: page}
paths:
  /cats:
    get:
      parameters: [{$ref: '#/parameters/Page'}]
      responses: {default: {}, 4XX: {}}
""",
        [Call("green", "GET", "/v1/cats?p%61ge", 503), Call("green", "GET", "/old/cats", 409)],
        "--base-path",
        "/v1",
        "--out",
        str(out),
    )
    assert not default.exists()
    data = json.loads(out.read_text())
    assert data["query"]["passed"] == 1
    assert data["status"]["never"] == [{"operation": "GET /cats", "status": "4XX"}]
    assert data["unmatched"] == [{"call": 2, "outcome": "passed", "status": 409}]
    assert not data["undocumented_status"]


def test_aliases_merge_and_guesses_do_not_count(tmp_path: Path) -> None:
    path = run_gaps(
        tmp_path,
        """
openapi: 3.0.0
servers: [{url: 'https://a.example/v1'}, {url: 'https://b.example/v2'}]
paths:
  /pets/{id}:
    get:
      responses: {200: {}, 404: {}}
  /pets/search:
    post: {}
""",
        [
            Call("green", "GET", "https://a.example/v1/pets/1", 200),
            Call("green", "GET", "https://b.example/v2/pets/2", 404),
            Call("red", "GET", "https://a.example/v1/pets/search", 405),
            Call("grey", "POST", "https://other.example/v2/pets/search", 401),
        ],
    )
    report = json.loads(path.read_text())
    assert report["operation"]["documented"] == 2
    assert report["operation"]["never"] == [{"operation": "POST /pets/search"}]
    assert report["status"]["passed"] == 2
    assert [row["call"] for row in report["unmatched"]] == [3, 4]
    assert report["unchecked_host"] == 0


@pytest.mark.parametrize("old", [False, True])
def test_output_refuses_existing_file_or_link(tmp_path: Path, old: bool) -> None:
    target = tmp_path / "gaps.json"
    if old:
        target.write_text("unchanged")
    else:
        target.symlink_to(tmp_path / "other")
    with pytest.raises(SystemExit) as caught:
        run_gaps(tmp_path, "openapi: 3.0.0\npaths: {/health: {get: {}}}", [])
    assert caught.value.code == 2
    assert not (tmp_path / "other").exists()
    if old:
        assert target.read_text() == "unchanged"


@pytest.mark.parametrize(
    "item",
    [
        "parameters: [{$ref: '#/absent'}]",
        "parameters: [{$ref: '#/components/parameters/loop'}]",
        "parameters: [{$ref: 'external.yaml#/page'}]",
        "responses: {42Z: {}}",
        "responses: []",
        "parameters: [{in: query, name: 7}]",
    ],
)
def test_unreadable_declaration_stops_before_writing(tmp_path: Path, item: str) -> None:
    doc = f"""
openapi: 3.0.0
components:
  parameters:
    loop: {{$ref: '#/components/parameters/loop'}}
paths:
  /items:
    get:
      {item}
"""
    with pytest.raises(SystemExit) as error:
        run_gaps(tmp_path, doc, [])
    assert error.value.code == 2
    assert not (tmp_path / "gaps.json").exists()


def test_no_passing_request_still_reports_all_gaps(tmp_path: Path) -> None:
    report = json.loads(
        run_gaps(tmp_path, "openapi: 3.1.0\npaths: {/a: {get: {responses: {204: {}}}}}", []).read_text()
    )
    assert report["operation"]["never"] == [{"operation": "GET /a"}]
    assert report["status"]["never"] == [{"operation": "GET /a", "status": "204"}]


def test_distinct_operations_that_expand_to_one_url_are_ambiguous(tmp_path: Path) -> None:
    report = json.loads(
        run_gaps(
            tmp_path,
            """
openapi: 3.1.0
paths:
  /items:
    get:
      servers: [{url: /v1}]
      responses: {200: {}}
  /v1/items:
    get:
      responses: {204: {}}
""",
            [Call("green", "GET", "/v1/items", 204)],
        ).read_text()
    )
    assert report["operation"]["passed"] == 0
    assert len(report["operation"]["never"]) == 2
    assert report["unmatched"] == [{"call": 1, "outcome": "passed", "status": 204}]


def test_parameter_reference_to_a_path_list(tmp_path: Path) -> None:
    report = json.loads(
        run_gaps(
            tmp_path,
            """
openapi: 3.0.0
paths:
  /a:
    parameters: [{in: query, name: q}]
    get: {}
  /b:
    get:
      parameters: [{$ref: '#/paths/~1a/parameters/0'}]
""",
            [Call("green", "GET", "/b?q=", 200)],
        ).read_text()
    )
    assert report["query"]["passed"] == 1
    assert report["query"]["never"] == [{"operation": "GET /a", "query": "q"}]


def test_show_lists_only_untouched_items_in_order(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    doc = """
openapi: 3.0.0
paths:
  /a:
    get:
      parameters: [{in: query, name: q}]
      responses: {200: {}, 400: {}, 404: {}}
  /b:
    post:
      responses: {default: {}}
  /c:
    get: {}
"""
    calls = [
        Call("green", "GET", "/a?private=data", 200),
        Call("red", "GET", "/a", 404),
        Call("grey", "GET", "/c", 200),
    ]
    default = run_gaps(tmp_path, doc, calls)
    summary = capsys.readouterr().out.replace(str(default), "")
    assert "--show" in summary and "/a" not in summary and "/b" not in summary
    path = tmp_path / "second.json"
    run_gaps(tmp_path, doc, calls, "--show", "--out", str(path))
    assert path.read_bytes() == default.read_bytes()
    output = capsys.readouterr().out
    assert output.split(f"Details in {path}\n")[1].splitlines() == [
        "POST /b",
        "GET /a  status 400",
        "GET /a  query q",
        "POST /b  status default",
    ]
    assert "private" not in output and "data" not in output


@pytest.mark.parametrize("size", [0, 40, 43])
def test_show_limit_and_control_characters(tmp_path: Path, capsys: pytest.CaptureFixture[str], size: int) -> None:
    paths = {f"/test/{i:02}": {"get": {}} for i in range(size)}
    paths["/ok"] = {"get": {"parameters": [{"in": "query", "name": "a\n\x1b[2J"}]}}
    calls = [Call("green", "GET", "/ok?a%0A%1B%5B2J=y" if size else "/ok", 200)]
    out = tmp_path / "private.json"
    run_gaps(tmp_path, json.dumps({"openapi": "3.1.0", "paths": paths}), calls, "--show", "--out", str(out))
    shown = capsys.readouterr().out.split(f"Details in {out}\n")[1].splitlines()
    if size == 0:
        assert shown == [r"GET /ok  query a\n\x1b[2J"]
    else:
        expected = [f"GET /test/{i:02}" for i in range(40)]
        assert shown == expected + (["and 3 more, see private.json"] if size > 40 else [])


def test_check_routes_before_treating_unmatched_calls_as_missing_tests(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = '{"openapi":"3.0.0","paths":{"/pets":{"get":{"responses":{"200":{}}}}}}'
    run_gaps(tmp_path, doc, [Call("green", "GET", "/v1/pets", 200)])
    text = capsys.readouterr().out
    assert "--base-path" in text and "/v1" not in text


def test_show_hides_values_but_keeps_parameter_names(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    doc = """
openapi: 3.0.0
paths:
  /a:
    get:
      parameters: [{in: query, name: token}, {in: query, name: "password=example-value"}]
  /token=example-value:
    get: {}
"""
    path = run_gaps(tmp_path, doc, [Call("green", "GET", "/a", 200)], "--show")
    output = capsys.readouterr().out
    assert "GET /a  query token" in output
    assert "example-value" not in output
    assert "example-value" in path.read_text()


def test_aliases_with_distinct_methods_credit_the_original_operations(tmp_path: Path) -> None:
    doc = """
openapi: 3.1.0
paths:
  /deployments/{idOrUrl}:
    get: {responses: {200: {}}}
  /deployments/{id}:
    delete: {responses: {204: {}}}
"""
    calls = [Call("green", "GET", "/deployments/blue", 200), Call("green", "DELETE", "/deployments/42", 204)]
    report = json.loads(run_gaps(tmp_path, doc, calls).read_text())
    assert report["operation"]["passed"] == report["status"]["passed"] == 2
    assert report["unmatched"] == []


@pytest.mark.parametrize("item", ["$ref: external.yaml#/pets", "get: {$ref: external.yaml#/listPets}"])
def test_split_description_identifies_the_missing_inline_definition(
    tmp_path: Path, item: str, capsys: pytest.CaptureFixture[str]
) -> None:
    doc = f"openapi: 3.0.0\npaths:\n  /pets:\n    {item}\n"
    with pytest.raises(SystemExit) as error:
        run_gaps(tmp_path, doc, [Call("green", "GET", "/pets", 200)])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "Inline referenced" in message and "external.yaml" not in message
    assert not (tmp_path / "gaps.json").exists()


def test_reference_under_status_does_not_hide_the_declared_code(tmp_path: Path) -> None:
    doc = """
openapi: 3.1.0
paths:
  /pets:
    get:
      responses:
        '200': {$ref: external.yaml#/ok}
"""
    result = run_gaps(tmp_path, doc, [Call("green", "GET", "/pets", 200)])
    assert json.loads(result.read_text())["status"]["passed"] == 1


def test_a_missing_description_says_where_to_get_one(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: a recording without a description leads to the next step instead of a system error."""
    recording = tmp_path / "suite.jsonl"
    SuiteRecording(["a"], {"a": "passed"}, [Call("a", "GET", "/x", 200)]).save(recording)
    with pytest.raises(SystemExit):
        main(["gaps", "--recording", str(recording), "--openapi", str(tmp_path / "openapi.json")])
    assert "No API description at" in capsys.readouterr().err
