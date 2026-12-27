import json
from typing import Any

from fake_boundary import SPEC, answer, request

from lesstests.api_traffic.api_specification import ApiDescription, Operation
from lesstests.api_traffic.parameter_constraints import ApiLimits, Limits
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpResponse
from lesstests.boundary.candidates import Candidate, CandidateFinder, EarlierAnswers
from lesstests.boundary.values import Kind, ValueDomain
from lesstests.record.recorded_test import RecordedTest
from lesstests.subject.java import JavaTest, Outcome
from lesstests.wire.plan import Change, Edit, Place, WirePlan

API = ApiDescription(
    [Operation("GET", "/store/order/{orderId}", frozenset()), Operation("POST", "/pet", frozenset())], ["/v2"]
)


def _record(*exchanges: Exchange) -> RecordedTest:
    return RecordedTest(JavaTest("suite.Pet", "test"), Outcome.PASSED, 1.0, list(exchanges))


def _finder(list_items: int | None = None) -> CandidateFinder:
    return CandidateFinder(API, ApiLimits(SPEC), list_items)


def test_every_made_up_value_is_a_candidate_with_its_limits() -> None:
    pet = {"id": 7, "name": "Rex", "status": "sold", "owner": None, "extra": True}
    record = _record(
        Exchange(request("POST", "/v2/pet?dry=1", pet), answer(200, {})),
        Exchange(request("GET", "/v2/store/order/5"), answer(200, {})),
    )
    found = _finder().find([record])
    assert [(c.position, c.operation, c.place.location, c.place.name, c.own) for c in found.found] == [
        (0, "POST /pet", "query", "dry", "1"),
        (0, "POST /pet", "body", "id", 7),
        (0, "POST /pet", "body", "name", "Rex"),
        (0, "POST /pet", "body", "status", "sold"),
        (0, "POST /pet", "body", "extra", True),
        (1, "GET /store/order/{orderId}", "path", "orderId", "5"),
    ]

    # The described type and limits win. A value the description does not hold takes the type of what was sent.
    by_name = {candidate.place.name: candidate.domain for candidate in found.found}
    assert by_name["orderId"] == ValueDomain(Kind.INTEGER, Limits("integer", lowest=1, highest=10), "5")
    assert by_name["status"].limits.listed == ("available", "sold")
    assert (by_name["dry"].kind, by_name["extra"].kind) == (Kind.INTEGER, Kind.BOOLEAN)
    assert not by_name["dry"].limits.bounded

    # The null has no type, so it is counted and left out.
    assert (found.without_type, found.from_answers, found.past_list_items) == (1, 0, 0)


def test_a_value_an_earlier_answer_held_is_no_candidate() -> None:
    record = _record(
        Exchange(request("GET", "/v2/store/order/5"), answer(200, {"id": 5, "petId": 3, "note": "abc"})),
        Exchange(request("POST", "/v2/pet", {"id": 3, "name": "abc", "status": "new"}), answer(200, {"id": 9})),
        Exchange(request("GET", "/v2/store/order/9"), answer(200, {})),
    )
    found = _finder().find([record])

    # The first order id is made up, although the answer to that same request holds it.
    assert [(c.position, c.place.name) for c in found.found] == [(0, "orderId"), (1, "status")]
    assert found.from_answers == 3


def test_words_of_an_answer_that_is_not_json_count_as_held() -> None:
    answers = EarlierAnswers()
    xml = HttpResponse(200, "", Headers(), Body(b"<Pet><id>12</id><name>Rex</name></Pet>"))
    answers.add(Exchange(request("GET", "/v2/pet/12"), xml))
    assert answers.holds(12) and answers.holds("Rex") and not answers.holds("1") and not answers.holds("Re")


def test_the_cap_on_list_items_leaves_the_later_items_out() -> None:
    users: list[dict[str, Any]] = [{"id": number, "tags": ["a", "b", "c"]} for number in range(4)]
    record = _record(Exchange(request("POST", "/v2/pet?tag=a&tag=b&tag=c", users), answer(200, {})))
    assert len(_finder().find([record]).found) == 3 + 4 * 4
    capped = _finder(list_items=2).find([record])

    # Two users with two tags each. The cap does not touch the repeats of a query value.
    assert [c.place.path for c in capped.found if c.place.location == "body"] == [
        (0, "id"),
        (0, "tags", 0),
        (0, "tags", 1),
        (1, "id"),
        (1, "tags", 0),
        (1, "tags", 1),
    ]
    assert len([c for c in capped.found if c.place.location == "query"]) == 3
    assert capped.past_list_items == 16 - 6


def test_a_candidate_plans_its_own_edit() -> None:
    place = Place("path", ("orderId",))
    domain = ValueDomain(Kind.INTEGER, Limits(), "5")
    candidate = Candidate("suite.Pet.test", 2, "GET /store/order/{orderId}", place, "5", domain)
    assert candidate.id == "suite.Pet.test#2:path:orderId"
    edit = Edit(2, "GET /store/order/{orderId}", Change(place, 1))
    assert candidate.edit(1) == edit
    assert candidate.plan(1, True) == WirePlan((edit,), True)
    assert json.dumps(candidate.plan(1, False).to_dict())


def test_a_packed_list_or_a_scalar_in_place_of_a_list_is_not_one_item() -> None:
    item = {"type": "string", "enum": ["ab", "c"]}
    array = {"type": "array", "items": item}
    params = [
        {"in": "query", "name": "packed", **array},
        {"in": "query", "name": "multi", "collectionFormat": "multi", **array},
        {"in": "body", "schema": {"properties": {"names": array}}},
    ]
    limits = ApiLimits({"swagger": "2.0", "paths": {"/pet": {"post": {"parameters": params}}}})
    record = _record(Exchange(request("POST", "/v2/pet?packed=ab,c&multi=ab", {"names": "ab"}), answer(200, {})))
    candidates = CandidateFinder(API, limits).find([record]).found
    assert [c.place.name for c in candidates if not c.domain.limits.skip] == ["multi"]


def test_report_names_distinguish_slashes_in_keys_from_nested_fields() -> None:
    body = {"a/b": 1, "a": {"b": 2}, "a~1b": 3}
    record = _record(Exchange(request("POST", "/v2/pet", body), answer(200, {})))
    candidates = _finder().find([record]).found
    assert len({candidate.id for candidate in candidates}) == 3
