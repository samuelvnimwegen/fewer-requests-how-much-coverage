import gzip
import json
import zlib
from typing import Any

import pytest

from lesstests.items.item import Item
from lesstests.items.routes import LearnedRoutes
from lesstests.items.traffic_items import TrafficItems
from lesstests.traffic.http_exchange import Exchange, HttpRequest, HttpResponse
from lesstests.traffic.recording import RecordedTest


class Traffic:
    """Builds tests out of single calls."""

    @staticmethod
    def call(line: str, sent: Any = None, status: int = 200, answer: bytes | Any = b"", coding: str = "") -> Exchange:
        method, target = line.split(" ")
        body = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        request = HttpRequest(method, target, body=b"" if sent is None else json.dumps(sent).encode())
        return Exchange(request, HttpResponse(status, headers=(("content-encoding", coding),), body=body))

    @staticmethod
    def items(*calls: Exchange) -> list[frozenset[Item]]:
        tests = [RecordedTest(str(number), exchanges=[call]) for number, call in enumerate(calls)]
        return list(TrafficItems(tests).per_test().values())


def test_a_call_shows_its_route_status_fields_and_parameters() -> None:
    sent, answer = {"name": "Rex", "tags": [{"id": 1}, {"id": 2}]}, {"id": 7, "owner": {}, "list": []}
    (items,) = Traffic.items(Traffic.call("POST /pets/12?dry=&limit=3", sent, 201, answer))
    assert {item[1] for item in items} == {"POST /pets/{}"}
    assert sorted(" ".join((item[0], *item[2:])) for item in items) == [
        *("answer 201 .id", "answer 201 .list", "answer 201 .owner", "field .name", "field .tags[].id"),
        *("parameter dry", "parameter limit", "route", "status 201"),
    ]


def test_a_packed_or_broken_body_is_read_as_far_as_possible() -> None:
    plain = b'{"id": 1}'
    bodies = [(plain, ""), (gzip.compress(plain), "gzip"), (zlib.compress(plain), "deflate")]
    bodies += [(gzip.compress(plain)[:-4], "gzip"), (b"[" * 100_000, ""), (b"\xff", "")]
    calls = [Traffic.call("GET /a", answer=body, coding=coding) for body, coding in bodies]
    shown = [("answer", "GET /a", "200", ".id") in items for items in Traffic.items(*calls)]
    assert shown == [True, True, True, False, False, False]


def test_only_a_field_with_a_few_values_shows_modes() -> None:
    calls = [Traffic.call(f"GET /a?sort={n % 2}&order=up&status={n}", {"dry": n > 5}) for n in range(13)]
    modes = {item[2:] for items in Traffic.items(*calls) for item in items if item[0] == "mode"}
    assert modes == {("sort", "0"), ("sort", "1"), (".dry", "True"), (".dry", "False")}


def test_routes_are_learned_from_the_values_in_the_traffic() -> None:
    lines = "GET /users/ann%20b/notes, GET /shops/users/notes, GET /teams/users, DELETE /users/12-ab-34-cd/?x=1, GET /"
    calls = [Traffic.call(line, answer={"name": "ann b", "kind": "users"}) for line in lines.split(", ")]
    routes = "GET /users/{}/notes, GET /shops/users/notes, GET /teams/users, DELETE /users/{}, GET /"
    assert ", ".join(LearnedRoutes(calls).route(call.request) for call in calls) == routes


@pytest.mark.parametrize(
    ("kind", "first", "second"),
    [
        ("application/x-www-form-urlencoded", b"grant_type=password", b"grant_type=refresh_token"),
        ("multipart/form-data; boundary=b", b'form-data; name="photo"', b'form-data; name="text"'),
        ("application/xml", b"<pet><name>a</name></pet>", b'<pet id="1"/>'),
    ],
)
def test_forms_uploads_and_xml_have_fields(kind: str, first: bytes, second: bytes) -> None:
    requests = [HttpRequest("POST", "/a", headers=(("Content-Type", kind),), body=body) for body in (first, second)]
    one, two = Traffic.items(*(Exchange(request, HttpResponse(200)) for request in requests))
    assert one - two and two - one


def test_a_collection_keeps_its_name_when_an_answer_holds_that_name() -> None:
    lines = ["GET /articles", "GET /v1/jobs/1", "GET /v1/pets/2"]
    calls = [Traffic.call(line, answer=["articles", "jobs", "pets"]) for line in lines]
    routes = ["GET /articles", "GET /v1/jobs/{}", "GET /v1/pets/{}"]
    assert [LearnedRoutes(calls).route(call.request) for call in calls] == routes
