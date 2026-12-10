import json
from pathlib import Path

import pytest

from lesstests.http.api import ApiDescription
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.http.limits import ApiLimits, Limits
from lesstests.record.recording import RecordedTest
from lesstests.subject.java import JavaTest, Outcome
from lesstests.twins.plan import Candidate, CarrierFinder, GenericTwins, TwinCap, TwinPlan, TwinPlanner
from lesstests.wire.plan import Change, Place

SPEC = {
    "swagger": "2.0",
    "basePath": "/v2",
    "paths": {
        "/pet": {
            "post": {
                "parameters": [
                    {
                        "in": "body",
                        "name": "body",
                        "schema": {
                            "type": "object",
                            "properties": {"id": {"type": "integer"}, "name": {"type": "string", "maxLength": 5}},
                        },
                    }
                ]
            }
        },
        "/pet/findByStatus": {
            "get": {
                "parameters": [
                    {"in": "query", "name": "status", "type": "string", "enum": ["available", "pending", "sold"]}
                ]
            }
        },
        "/store/order/{orderId}": {
            "get": {"parameters": [{"in": "path", "name": "orderId", "type": "integer", "minimum": 1, "maximum": 10}]}
        },
    },
}
JSON = Headers((("Content-Type", "application/json"),))
STATUS = Place("query", ("status", 0))
ORDER = Place("path", ("orderId",))
NAME = Place("body", ("name",))


def _exchange(method: str, target: str, body: str = "", answer: str = "{}", status: int = 200) -> Exchange:
    request = HttpRequest(method, target, JSON, Body(body.encode()))
    return Exchange(request, HttpResponse(status, "OK", JSON, Body(answer.encode())))


def _test(name: str, *exchanges: Exchange, outcome: Outcome = Outcome.PASSED) -> RecordedTest:
    return RecordedTest(JavaTest("suite.Api", name), outcome, 1.0, list(exchanges))


@pytest.fixture
def finder(tmp_path: Path) -> CarrierFinder:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(SPEC))
    return CarrierFinder(ApiDescription.load(spec), ApiLimits.load(spec))


RECORDS = [
    _test(
        "kept",
        _exchange("POST", "/v2/pet", '{"id": 5, "name": "rex"}', '{"id": 5, "name": "rex"}'),
        _exchange("GET", "/v2/store/order/5"),
        _exchange("GET", "/v2/pet/findByStatus?status=available"),
    ),
    _test("dropped", _exchange("GET", "/v2/pet/findByStatus?status=pending")),
    _test("failing", _exchange("GET", "/v2/store/order/3"), outcome=Outcome.FAILED),
]


def test_a_value_that_an_earlier_answer_held_is_no_candidate(finder: CarrierFinder) -> None:
    carriers = finder.carriers(RECORDS[0])
    assert [carrier.operation for carrier in carriers] == [
        "POST /pet",
        "GET /store/order/{orderId}",
        carriers[2].operation,
    ]

    # The order id 5 came back in the answer to the POST, so only the POST body and the status are candidates.
    assert [candidate.place for candidate in carriers[0].candidates] == [Place("body", ("id",)), NAME]
    assert carriers[1].candidates == []
    status = carriers[2].candidate(STATUS)
    assert status is not None and status.value == "available" and status.limits is not None


def test_arm_t_sends_dropped_values_first_then_off_points_then_edges(finder: CarrierFinder) -> None:
    planner = TwinPlanner(RECORDS, ["suite.Api.kept", "suite.Api.failing"], finder, TwinCap(carrier=3, test=12))

    # The failing kept test carries nothing. The dropped test gave its status to the only carrier of that operation.
    plan = planner.plan("T")
    assert "suite.Api.failing" not in plan.twins
    twins = plan.twins["suite.Api.kept"]
    on_status = [twin for twin in twins if twin.position == 2]
    assert [(twin.source, twin.change.value) for twin in on_status] == [
        ("dropped", "pending"),
        ("off point", "availablex"),
        ("edge", "sold"),
    ]
    assert on_status[0].detail == "suite.Api.dropped"
    assert on_status[1].inside is False and on_status[2].inside is True
    assert {twin.name for twin in twins} == {f"{twin.position}.{index}" for twin in twins for index in [twin.name[2:]]}


def test_the_test_cap_keeps_the_earlier_sources(finder: CarrierFinder) -> None:
    planner = TwinPlanner(RECORDS, ["suite.Api.kept"], finder, TwinCap(carrier=4, test=2))
    plan = planner.plan("T")
    assert [twin.source for twin in plan.twins["suite.Api.kept"]] == ["off point", "dropped"]
    assert plan.size == 2


def test_control_arms_get_at_most_the_twins_of_arm_t_per_carrier(finder: CarrierFinder) -> None:
    planner = TwinPlanner(RECORDS, ["suite.Api.kept"], finder, TwinCap(carrier=3, test=12))
    counts = {
        arm: [twin.position for twin in planner.plan(arm, 4).twins["suite.Api.kept"]] for arm in ("T", "TR", "TF")
    }
    assert counts["T"] == counts["TF"]
    assert all(counts[arm].count(position) <= counts["T"].count(position) for arm in counts for position in counts["T"])

    # The status list holds only two values besides the sent one, so random draws can fill no more twins there.
    assert counts["TR"] == [0, 0, 0, 2, 2]
    random = planner.plan("TR", 4).twins["suite.Api.kept"]
    assert all(twin.inside is not False for twin in random)
    assert all(twin.detail == "seed 4" for twin in random)
    assert planner.plan("TR", 4).to_dict() == planner.plan("TR", 4).to_dict()
    assert planner.plan("TR", 4).to_dict() != planner.plan("TR", 5).to_dict()


def test_generic_changes_rotate_their_kinds_and_fit_the_place() -> None:
    query = Candidate(STATUS, "available", None)
    path = Candidate(ORDER, "5", None)
    body = Candidate(NAME, "rex", None)
    assert GenericTwins.change(query, "drop") == Change(STATUS, None, remove=True)
    assert GenericTwins.change(path, "drop") is None
    assert GenericTwins.change(path, "null") is None
    assert GenericTwins.change(body, "null") == Change(NAME, None)
    assert GenericTwins.change(path, "swap") == Change(ORDER, "x")
    assert GenericTwins.change(body, "swap") == Change(NAME, 1)
    assert GenericTwins.change(Candidate(NAME, 7, None), "swap") == Change(NAME, "7")
    assert GenericTwins.change(body, "repeat") == Change(NAME, "rex" * 1000)
    assert GenericTwins.change(path, "negate") == Change(ORDER, "-5")
    assert GenericTwins.change(body, "negate") is None


def test_a_text_number_with_a_leading_zero_is_read_as_a_number() -> None:
    zip_code = Candidate(STATUS, "02134", None)
    assert GenericTwins.change(zip_code, "negate") == Change(STATUS, "-2134")
    assert GenericTwins.change(Candidate(ORDER, "007", None), "swap") == Change(ORDER, "x")
    assert GenericTwins.change(Candidate(ORDER, "-0.50", None), "negate") == Change(ORDER, "0.5")


def test_a_body_that_is_one_bare_value_cannot_be_dropped() -> None:
    bare = Candidate(Place("body", ()), "secret", None)
    assert GenericTwins.change(bare, "drop") is None
    assert GenericTwins.change(bare, "null") == Change(Place("body", ()), None)


def test_inside_reads_lists_ranges_and_lengths() -> None:
    assert Candidate(STATUS, "sold", Limits("string", listed=("sold",))).inside("x") is False
    assert Candidate(ORDER, "5", Limits("integer", 1, 10)).inside("11") is False
    assert Candidate(ORDER, "5", Limits("integer", 1, 10)).inside(10) is True
    assert Candidate(NAME, "rex", Limits("string", longest=5)).inside("abcdef") is False
    assert Candidate(NAME, "rex", None).inside("abcdef") is None


def test_a_plan_survives_its_file_and_names_each_twin_in_the_wire_plan(finder: CarrierFinder, tmp_path: Path) -> None:
    plan = TwinPlanner(RECORDS, ["suite.Api.kept"], finder, TwinCap()).plan("TF")
    digest = plan.save(tmp_path / "plan.json")
    assert (tmp_path / "plan.sha256").read_text().startswith(digest)
    loaded = TwinPlan.load(tmp_path / "plan.json")
    assert loaded == plan
    first = plan.twins["suite.Api.kept"][0]
    wire = loaded.wire("suite.Api.kept", {first.name})
    assert [(extra.position, extra.tag, extra.changes) for extra in wire.extras] == [
        (first.position, first.name, (first.change,))
    ]
    assert loaded.wire("suite.Api.other").empty


def test_a_cap_below_zero_is_refused() -> None:
    with pytest.raises(ValueError, match="below 0"):
        TwinCap(4, -1)


def test_an_unknown_arm_is_refused(finder: CarrierFinder) -> None:
    with pytest.raises(ValueError, match="Unknown arm"):
        TwinPlanner(RECORDS, ["suite.Api.kept"], finder, TwinCap()).plan("B")
