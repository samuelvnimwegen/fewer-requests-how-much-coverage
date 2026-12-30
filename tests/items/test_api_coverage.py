"""Checks for the eight coverage criteria."""

import json
from argparse import Namespace
from pathlib import Path

import pytest

from lesstests.commands.coverage import CoverageCommand
from lesstests.items.api_coverage import ApiCoverage
from lesstests.traffic.http_exchange import Exchange, HttpRequest, HttpResponse
from lesstests.traffic.openapi import ApiDescription
from lesstests.traffic.recording import RecordedTest, SuiteRecording

PET = {
    "properties": {
        "sold": {"type": "boolean"},
        "tags": {"type": "array", "items": {"properties": {"kind": {"enum": ["a", "b"]}}}},
        "mother": {"$ref": "#/definitions/Pet"},
    }
}
SWAGGER = {
    "swagger": "2.0",
    "basePath": "/v2",
    "produces": ["application/json"],
    "definitions": {"Pet": PET},
    "paths": {
        "/pet": {
            "get": {
                "parameters": [{"in": "query", "name": "status", "type": "array", "items": {"enum": ["new", "old"]}}],
                "responses": {"200": {}, "default": {}},
            },
            "post": {
                "consumes": ["application/json", "application/xml", "image/*"],
                "parameters": [{"in": "body", "name": "body", "schema": {"$ref": "#/definitions/Pet"}}],
                "responses": {"405": {}},
            },
        },
        "/pet/{id}": {"get": {"parameters": [{"in": "path", "name": "id"}, {"in": "header", "name": "X-Key"}]}},
    },
}


class TestApiCoverage:
    """Check which items a request covers."""

    @staticmethod
    def items(document: dict, request: HttpRequest, status: int = 200, kind: str = "") -> set[str]:
        """Cover one exchange and write every item as text."""
        test = RecordedTest("t", exchanges=[Exchange(request, HttpResponse(status, headers=(("content-type", kind),)))])
        return {" ".join(item) for item in ApiCoverage([test], ApiDescription(document)).per_test()["t"]}

    def test_query(self) -> None:
        """A list in one text gives one value per part, and an undocumented value gives none."""
        found = self.items(SWAGGER, HttpRequest("GET", "/v2/pet?status=new,odd"), 200, "application/problem+json")
        parameter, value = "parameter GET /pet query:status", "parameter_value GET /pet query:status=new"
        kind, status = "response_type GET /pet application/json", {"status GET /pet 200", "status_class GET /pet 2xx"}
        assert found == {"path /pet", "operation GET /pet", parameter, value, kind} | status

    def test_path_and_header(self) -> None:
        """A path parameter always counts and a header name ignores case."""
        found = self.items(SWAGGER, HttpRequest("GET", "/v2/pet/1", headers=(("x-key", "1"),)))
        assert {"parameter GET /pet/{id} path:id", "parameter GET /pet/{id} header:X-Key"} < found

    @pytest.mark.parametrize(
        ("kind", "body", "values"),
        [
            ("json", b'{"sold": true, "tags": [{"kind": "b"}]}', {"sold=true", "tags[].kind=b"}),
            ("json", b'{"sold": "true", "mother": {"sold": false}}', set()),
            ("xml", b"<Pet><sold>false</sold><tags><kind>a</kind></tags></Pet>", {"sold=false", "tags[].kind=a"}),
        ],
    )
    def test_body(self, kind: str, body: bytes, values: set[str]) -> None:
        """JSON compares by type and XML by text. A schema inside itself stops at the first visit."""
        headers = (("Content-Type", f"application/{kind}; charset=utf-8"),)
        found = self.items(SWAGGER, HttpRequest("POST", "/v2/pet", headers=headers, body=body), 405)
        assert {"parameter POST /pet body:body", f"request_type POST /pet application/{kind}"} < found
        assert {item.partition("body:")[2] for item in found if item.startswith("parameter_value")} == values

    def test_command(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """The command counts the suite and compares picks of the same size."""
        requests = [HttpRequest("GET", target) for target in ("/v2/pet", "/v2/pet?status=old", "/v2/pet/1", "/v2/pet")]
        tests = [RecordedTest(f"t{n}", exchanges=[Exchange(r, HttpResponse(200))]) for n, r in enumerate(requests)]
        SuiteRecording(tests).save(tmp_path)
        (tmp_path / "api.json").write_text(json.dumps(SWAGGER))
        args = Namespace(recording=tmp_path, openapi=tmp_path / "api.json", compare=["random", "greedy", "fast++"])
        assert CoverageCommand().run(args) == 0
        lines = [line.split() for line in capsys.readouterr().out.splitlines()]
        assert ["operation", "2", "of", "3"] in lines
        assert ["reduce", "9.0", "9.0", "6.0"] in lines
        assert ["greedy", "9.0", "9.0", "6.0"] in lines
