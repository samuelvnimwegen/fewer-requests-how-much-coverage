import json
from pathlib import Path

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.merge.merger import MapArgument, MapPair, MergePlanner
from lesstests.record.recorded_test import RecordedTest
from lesstests.subject.java import JavaTest, Outcome


def _planner(tmp_path: Path) -> MergePlanner:
    params = [{"in": place, "name": name} for place, name in (("query", "x"), ("header", "x"), ("query", "y"))]
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/pets": {"get": {"parameters": params}}}}))
    source = tmp_path / "small"
    source.mkdir()
    (source / "Api.java").write_text("""
package small;
public class Api {
    void lesstestsMerged1() {}
    void lesstestsMerged1_() {}
    @Test public void a() { get("/pets", Map.of("y", "2"), null); }
    @Test public void b() { get("/pets", Map.of("x", "1"), Map.of("X", "3")); }
}
""")
    records = []
    for name, query, headers in (("a", "y=2", Headers()), ("b", "x=1", Headers((("X", "3"),)))):
        request = HttpRequest("GET", "/pets?" + query, headers, Body())
        exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
        records.append(RecordedTest(JavaTest("small.Api", name), Outcome.PASSED, 1, [exchange]))
    return MergePlanner(records, ApiDescription.load(spec), tmp_path)


def test_same_name_in_two_places_counts_twice_for_the_base(tmp_path: Path) -> None:
    (merged,) = _planner(tmp_path).first_round()
    assert merged.base.method == "b"
    assert [pair.name for pair in merged.query] == ["y"]


def test_a_merge_avoids_a_method_that_is_already_in_the_class(tmp_path: Path) -> None:
    planner = _planner(tmp_path)
    (merged,) = planner.first_round()
    assert merged.test.method == "lesstestsMerged1__"
    assert planner.first_round() == [merged]


def test_an_expression_that_starts_with_a_string_is_not_a_literal_key() -> None:
    pair = MapPair('"x" + "y"', '"one"')
    assert not pair.portable
    assert MapArgument(1, 2, (pair, MapPair('"a"', "variable"))).names() == {"a"}


def test_java_escapes_are_read_as_one_key() -> None:
    key = MapPair(r'"\uu0078"', '"a"')
    assert MapArgument(1, 2, (key, MapPair('"y"', '"b"'))).names() == {"x", "y"}

    assert MapPair(r'"one\stwo"', '"a"').name == "one two"
    assert MapPair(r'"\400"', '"a"').name == " 0"
