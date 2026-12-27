import gzip
import json

from lesstests.suite.items import TrafficItems
from lesstests.suite.layout import Call, SuiteRecording


def _recording(*calls: Call) -> SuiteRecording:
    tests = list(dict.fromkeys(call.test for call in calls))
    return SuiteRecording(tests, dict.fromkeys(tests, "passed"), list(calls))


def _post(test: str, body: object, target: str = "/x") -> Call:
    return Call(test, "POST", target, 200, json.dumps(body).encode())


def test_one_request_gives_an_item_in_every_family_it_touches() -> None:
    """Requirement: Operation, status, query name, answer field and request field are all read from one call."""
    answer = json.dumps({"id": 1, "tags": [{"k": 1}]}).encode()
    call = Call("a", "POST", "/things?limit=2&limit=3", 201, json.dumps({"name": "x"}).encode(), answer)
    assert TrafficItems(_recording(call)).per_test["a"].items == {
        ("operation", "POST /things"),
        ("status", "POST /things", "201"),
        ("parameter", "POST /things", "limit"),
        ("answer", "POST /things", ".id"),
        ("answer", "POST /things", ".tags[].k"),
        ("fields", "POST /things", ".name"),
    }


def test_items_use_the_learned_route_shape() -> None:
    """Requirement: Two tests that read different things of one kind reach the same items."""
    made = _post("a", {"uid": "books"}, "/indexes")
    calls = [made, Call("a", "GET", "/indexes/books", 200), Call("b", "GET", "/indexes/books", 200)]
    items = TrafficItems(_recording(*calls)).per_test
    assert ("operation", "GET /indexes/{name}") in items["a"].items
    assert items["b"].items == {("operation", "GET /indexes/{name}"), ("status", "GET /indexes/{name}", "200")}


def test_a_mode_needs_two_values_across_the_suite() -> None:
    """Requirement: A switch that only ever had one value is no mode item."""
    one = TrafficItems(_recording(_post("a", {"enabled": True}))).per_test
    assert not any(item[0] == "modes" for item in one["a"].items)
    two = TrafficItems(_recording(_post("a", {"enabled": True}), _post("b", {"enabled": False}))).per_test
    assert ("modes", "POST /x", ".enabled", "true") in two["a"].items
    assert ("modes", "POST /x", ".enabled", "false") in two["b"].items


def test_commands_and_readbacks_are_read_as_the_tool_reads_them() -> None:
    """Requirement: The tool's own families run on the layout with no change."""
    create = Call("a", "POST", "/loans?command=approve", 200, json.dumps({"amount": 5}).encode(), b'{"resourceId": 7}')
    read = Call("a", "GET", "/loans/7", 200, b"", json.dumps({"amount": 5}).encode())
    items = TrafficItems(_recording(create, read)).per_test["a"].items
    assert ("commands", "POST /loans", "approve") in items
    assert ("readbacks", "/loans", "amount") in items


def test_a_test_with_no_request_has_no_items() -> None:
    """Requirement: A listed test that sent nothing still gets an empty item set."""
    recording = SuiteRecording(["a", "b"], {"a": "passed", "b": "passed"}, [Call("a", "GET", "/", 200)])
    assert TrafficItems(recording).per_test["b"].items == frozenset()


def test_joined_items_are_the_union() -> None:
    """Requirement: The items of a group are the items any of its tests reaches."""
    rule = TrafficItems(_recording(Call("a", "GET", "/a", 200), Call("b", "GET", "/b", 200)))
    assert rule.of(["a", "b"]).items == rule.per_test["a"].items | rule.per_test["b"].items
    assert rule.of([]).items == frozenset()


def test_invalid_query_bytes_do_not_merge_with_each_other_or_valid_text() -> None:
    encoded = ["%FF", "%FE", "%EF%BF%BD", "%25FF"]
    calls = [Call(code, "GET", f"/x?{code}=&command={code}", 200) for code in encoded]
    items = TrafficItems(_recording(*calls)).of(encoded).items
    for family in ("parameter", "commands"):
        assert len({item[2] for item in items if item[0] == family and item[2] != "command"}) == len(encoded)
    assert len({call.query[0][0] for call in calls}) == len(encoded)
    assert len({call.query[1][1] for call in calls}) == len(encoded)


def test_equal_bytes_with_different_codings_do_not_share_answer_items() -> None:
    data = gzip.compress(b'{"id":1}')
    legacy = Call("legacy", "GET", "/x", 200, answer_body=data)
    opaque = Call("opaque", "GET", "/x", 200, answer_body=data, codings=("", "stacked"))
    field = ("answer", "GET /x", ".id")
    for calls in [(legacy, opaque), (opaque, legacy)]:
        items = TrafficItems(_recording(*calls)).per_test
        assert field in items["legacy"].items
        assert field not in items["opaque"].items
