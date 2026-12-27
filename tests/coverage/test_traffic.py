import gzip
import json
from decimal import Decimal

import pytest

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.failures import Failure
from lesstests.coverage.restcov import CoverageItem, CoverageSet, Criterion
from lesstests.coverage.traffic import Request, TrafficCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.subject.java import JavaTest, Outcome


def _exchange(method: str, target: str, body: object = None, result: object = None, status: int = 200) -> Exchange:
    return Exchange(
        HttpRequest(method, target, Headers(), Body(json.dumps(body).encode())),
        HttpResponse(status, "", Headers(), Body(json.dumps(result).encode())),
    )


def _record(name: str, *exchanges: Exchange) -> RecordedTest:
    return RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1, list(exchanges))


def _traffic(records: list[RecordedTest], *families: str) -> TrafficCoverage:
    paths = ["/orders/new", "/orders/{id}"]
    full = CoverageSet(CoverageItem(Criterion.PATH, path) for path in paths)
    return TrafficCoverage.collect(records, ApiDescription([], ["/api"]), full, families)


def test_commands_and_fields_fold_ids_and_indices_without_merging_literal_paths() -> None:
    """Requirement: Commands and nested fields belong to their recorded operation."""
    a = _record("a", _exchange("PUT", "/api/orders/5?command=set%20x&command=start", {"rows": [{"x": 1}, {"x": 2}]}))
    b = _record("b", _exchange("PUT", "/api/orders/8/?command=start", {"rows": [{"x": 3}]}))
    c = _record("c", _exchange("PUT", "/api/orders/new?command=start", {"rows": []}))
    traffic = _traffic([a, b, c], "commands", "fields")
    assert traffic.witnesses["commands"] == {
        ("PUT /orders/{id}", "set x"): {a.test},
        ("PUT /orders/{id}", "start"): {a.test, b.test},
        ("PUT /orders/new", "start"): {c.test},
    }
    assert traffic.witnesses["fields"] == {
        ("PUT /orders/{id}", ".rows[].x"): {a.test, b.test},
        ("PUT /orders/new", ".rows"): {c.test},
    }


def test_modes_use_suite_wide_choices_per_operation() -> None:
    """Requirement: Modes keep typed boolean and named choices with two through twelve values."""
    records = [
        _record(
            str(i),
            _exchange(
                "POST",
                "/api/orders/new",
                {
                    "switch": bool(i % 2),
                    "rateType": i % 12,
                    "payMethod": i,
                    "alwaysEnabled": True,
                    "format": i % 2,
                    "flagType": True if i % 2 else 1,
                },
            ),
        )
        for i in range(13)
    ]
    modes = _traffic(records, "modes").witnesses["modes"]
    op = "POST /orders/new"
    assert set(modes) == {
        (op, ".switch", "true"),
        (op, ".switch", "false"),
        (op, ".flagType", "true"),
        (op, ".flagType", "1"),
        *((op, ".rateType", str(i)) for i in range(12)),
    }


def test_readback_requires_matching_resource_field_type_and_value_in_one_test() -> None:
    """Requirement: A successful read must echo a scalar written on creation in the same test."""
    create = _exchange("POST", "/people/42/orders", {"colour": "red", "active": True, "size": 2}, {"resourceId": 7})
    read = _exchange("GET", "/people/42/orders/7?full=yes", result={"colour": "red", "active": 1, "size": 3})
    a = _record("a", create, read)
    records = [a, _record("b", read, create), _record("c", read), _record("d", create)]
    assert _traffic(records, "readbacks").witnesses == {"readbacks": {("/people/{}/orders", "colour"): {a.test}}}


@pytest.mark.parametrize("event", ["update", "duplicate", "wrong id", "failed create", "failed read"])
def test_readback_excludes_invalid_witnesses(event: str) -> None:
    """Requirement: An ambiguous create or a failed or unrelated read gives no witness."""
    create = _exchange(
        "POST", "/orders", {"colour": "red"}, {"resourceId": 7}, 400 if event == "failed create" else 201
    )
    path = "/orders/8" if event == "wrong id" else "/orders/7"
    read = _exchange("GET", path, result={"colour": "red"}, status=400 if event == "failed read" else 200)
    between = {"update": [_exchange("PATCH", path)], "duplicate": [create]}.get(event, [])
    assert _traffic([_record("a", create, *between, read)], "readbacks").witnesses == {"readbacks": {}}


def test_a_gzip_body_gives_the_same_fields_as_a_plain_one() -> None:
    """Requirement: A request body sent with gzip counts its fields like an uncompressed body."""
    data = json.dumps({"items": [[{"colour": "red"}]]}).encode()
    packed = Exchange(
        HttpRequest("POST", "/api/orders/new", Headers((("Content-Encoding", "gzip"),)), Body(gzip.compress(data))),
        HttpResponse(200, "", Headers(), Body()),
    )
    broken = Exchange(
        HttpRequest("POST", "/api/orders/new", Headers((("Content-Encoding", "gzip"),)), Body(data)),
        HttpResponse(200, "", Headers(), Body()),
    )
    a, b = _record("a", packed), _record("b", broken)
    assert _traffic([a, b], "fields").witnesses["fields"] == {("POST /orders/new", ".items[][].colour"): {a.test}}


def test_a_path_of_the_requests_own_method_wins_over_a_literal_path_of_another_method() -> None:
    """Requirement: A request belongs to an operation of its own method when one covers its path."""
    full = CoverageSet(
        [
            CoverageItem(Criterion.PATH, "/orders/new"),
            CoverageItem(Criterion.PATH, "/orders/{id}"),
            CoverageItem(Criterion.OPERATION, "GET /orders/new"),
            CoverageItem(Criterion.OPERATION, "put /orders/{id}"),
        ]
    )
    a = _record("a", _exchange("PUT", "/api/orders/new?command=x"), _exchange("GET", "/api/orders/new?command=y"))
    b = _record("b", _exchange("PUT", "/api/orders/old?command=x"))
    commands = TrafficCoverage.collect([a, b], ApiDescription([], ["/api"]), full, ("commands",)).witnesses["commands"]
    assert commands == {("PUT /orders/{id}", "x"): {a.test, b.test}, ("GET /orders/new", "y"): {a.test}}


def test_a_named_choice_inside_an_array_is_a_mode() -> None:
    """Requirement: A choice field that holds a list still gives one mode per value."""
    a = _record("a", _exchange("POST", "/api/orders/new", {"paymentMethod": ["cash", "card"]}))
    assert set(_traffic([a], "modes").witnesses["modes"]) == {
        ("POST /orders/new", ".paymentMethod[]", '"cash"'),
        ("POST /orders/new", ".paymentMethod[]", '"card"'),
    }


def test_a_body_nested_deeper_than_the_decoder_allows_gives_no_fields() -> None:
    """Requirement: A body the JSON decoder cannot walk gives no fields and no crash."""
    deep = Exchange(
        HttpRequest("POST", "/api/orders/new", Headers(), Body(b"[" * 100_000 + b"0" + b"]" * 100_000)),
        HttpResponse(200, "", Headers(), Body()),
    )
    assert _traffic([_record("a", deep)], "fields").witnesses["fields"] == {}


def test_a_rejected_update_keeps_the_readback_and_another_host_gives_none() -> None:
    """Requirement: Only a successful change on the same host ends a pending read back."""

    def on(host: str, exchange: Exchange) -> Exchange:
        request = exchange.request
        return Exchange(
            HttpRequest(request.method, request.target, Headers((("Host", host),)), request.body), exchange.response
        )

    create = _exchange("POST", "/orders", {"colour": "red"}, {"resourceId": 7}, 201)
    rejected = _exchange("PATCH", "/orders/7", status=403)
    read = _exchange("GET", "/orders/7", result={"colour": "red"})
    a = _record("a", on("a.example", create), on("a.example", rejected), on("a.example", read))
    b = _record("b", on("a.example", create), on("b.example", read))
    assert _traffic([a, b], "readbacks").witnesses == {"readbacks": {("/orders", "colour"): {a.test}}}


def _failed(name: str, message: str, *exchanges: Exchange) -> tuple[RecordedTest, Failure]:
    record = RecordedTest(JavaTest("suite.Api", name), Outcome.FAILED, 1, list(exchanges))
    return record, Failure("java.lang.AssertionError", message)


def test_red_tests_that_fail_the_same_check_on_the_same_operation_share_one_disagreement() -> None:
    """Requirement: The item is the operation of the last answer with the expected and the found value."""
    a, why_a = _failed("a", "expected [400] but found [404]", _exchange("GET", "/api/orders/5", status=404))
    b, why_b = _failed("b", "order 8 expected [400] but found [404]", _exchange("GET", "/api/orders/8", status=404))
    c, why_c = _failed(
        "c",
        "expected [200] but found [404]",
        _exchange("PUT", "/api/orders/new", {"x": 1}),
        _exchange("GET", "/api/orders/9", status=404),
    )
    green = _record("green", _exchange("GET", "/api/orders/5", status=404))
    silent, _ = _failed("silent", "", _exchange("GET", "/api/orders/5"))
    empty, why_empty = _failed("empty", "expected [1] but found [2]")
    full = CoverageSet(CoverageItem(Criterion.PATH, path) for path in ["/orders/new", "/orders/{id}"])
    failures = {a.test: why_a, b.test: why_b, c.test: why_c, empty.test: why_empty}
    records = [a, b, c, green, silent, empty]
    traffic = TrafficCoverage.collect(records, ApiDescription([], ["/api"]), full, ("disagreements",), failures)
    assert traffic.witnesses["disagreements"] == {
        ("GET /orders/{id}", "400", "404"): {a.test, b.test},
        ("GET /orders/{id}", "200", "404"): {c.test},
    }
    assert _traffic(records, "disagreements").witnesses == {"disagreements": {}}


def test_a_disagreement_masks_the_values_the_test_sent_in_any_request() -> None:
    """Requirement: Two tests that check their own made up value disagree in the same way."""

    def named(name: str, pet: str) -> tuple[RecordedTest, Failure]:
        create = _exchange("PUT", "/api/orders/new?owner=someone", {"pet": {"name": pet, "age": 12345}})
        read = _exchange("GET", f"/api/orders/{pet}-tag")
        return _failed(name, f"expected [{pet} of someone, 12345] but found [{pet}-tag]", create, read)

    (a, why_a), (b, why_b) = named("a", "rex-one"), named("b", "bella-two")
    full = CoverageSet(CoverageItem(Criterion.PATH, path) for path in ["/orders/new", "/orders/{id}"])
    traffic = TrafficCoverage.collect(
        [a, b], ApiDescription([], ["/api"]), full, ("disagreements",), {a.test: why_a, b.test: why_b}
    )
    assert traffic.witnesses["disagreements"] == {
        ("GET /orders/{id}", "<sent> of <sent>, <number>", "<sent>"): {a.test, b.test}
    }


def test_a_request_lists_the_path_query_and_body_values_it_sent() -> None:
    exchange = _exchange("PUT", "/api/shops/7/orders/rex%20one?size=big&empty=", {"pet": ["dog", 3.5, True, None]})
    assert Request(exchange, "PUT /shops/{shop}/orders/{id}").sent == {"7", "rex one", "big", "dog", "3.5"}
    assert Request(exchange, "PUT <unmatched>").sent == {"big", "dog", "3.5"}


def test_witnesses_inside_a_pool_drop_the_other_tests_and_the_items_they_alone_show() -> None:
    a, b = JavaTest("suite.Api", "a"), JavaTest("suite.Api", "b")
    traffic = TrafficCoverage({"fields": {("x",): {a, b}, ("y",): {b}}, "commands": {("z",): {b}}})
    assert traffic.within([a]).witnesses == {"fields": {("x",): {a}}, "commands": {}}


def test_tests_that_time_out_on_one_operation_share_one_disagreement() -> None:
    """Requirement: The test's own name in a timeout message does not make the item its own."""
    kind = "org.testng.internal.thread.ThreadTimeoutException"
    records, failures = [], {}
    for name in ("a", "b"):
        record, _ = _failed(name, "", _exchange("GET", "/api/orders/5"))
        records.append(record)
        failures[record.test] = Failure(kind, f"Method suite.Api.{name}() didn't finish within the time-out 5000")
    full = CoverageSet([CoverageItem(Criterion.PATH, "/orders/{id}")])
    traffic = TrafficCoverage.collect(records, ApiDescription([], ["/api"]), full, ("disagreements",), failures)
    found = f"{kind}: Method <test>() didn't finish within the time-out <number>"
    assert traffic.witnesses["disagreements"] == {("GET /orders/{id}", "", found): {r.test for r in records}}


def test_fields_and_readbacks_share_decoded_bodies_within_one_exchange(monkeypatch: pytest.MonkeyPatch) -> None:
    create = _exchange("POST", "/orders", {"x": 1}, {"resourceId": 2})
    read = _exchange("GET", "/orders/2", result={"x": 1, "id": 2})
    decoded: list[bytes] = []
    loads = json.loads

    def counted(data: bytes, *, parse_float: type[Decimal]) -> object:
        decoded.append(data)
        return loads(data, parse_float=parse_float)

    monkeypatch.setattr(json, "loads", counted)
    result = _traffic([_record("a", create, read)], "fields", "readbacks")
    assert set(result.witnesses["readbacks"]) == {("/orders", "x")}
    assert decoded.count(create.request.body.data) == 1
    assert decoded.count(read.response.body.data) == 1
