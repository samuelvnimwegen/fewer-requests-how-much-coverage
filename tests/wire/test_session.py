import http.client
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from lesstests.api_traffic.api_specification import ApiDescription, Operation
from lesstests.api_traffic.request_response import Body, Headers, HttpRequest, HttpResponse
from lesstests.record.proxy import Address, RecordingProxy
from lesstests.wire.plan import Change, Edit, Extra, Place, WirePlan
from lesstests.wire.session import WireSession

API = ApiDescription(
    [Operation("POST", "/pet", frozenset()), Operation("GET", "/pet/{petId}", frozenset())],
    ["/v2"],
)
PET_ID = Place("path", ("petId",))
BODY_ID = Place("body", ("id",))


class Service(BaseHTTPRequestHandler):
    """Answers with what it got, as JSON: the method, the target and the parsed body."""

    protocol_version = "HTTP/1.1"
    seen: list[str] = []

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        Service.seen.append(f"{self.command} {self.path}")
        answer = json.dumps({"method": self.command, "target": self.path, "body": body}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = _answer  # noqa: N815

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def upstream() -> Iterator[Address]:
    Service.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Address("127.0.0.1", server.server_address[1])
    server.shutdown()
    server.server_close()


def _call(port: int, method: str, target: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        data = json.dumps(body).encode() if body is not None else None
        connection.request(method, target, body=data, headers={"Content-Type": "application/json"})
        return json.loads(connection.getresponse().read())
    finally:
        connection.close()


def _request(method: str, target: str, body: str = "") -> HttpRequest:
    return HttpRequest(method, target, Headers((("Content-Type", "application/json"),)), Body(body.encode()))


def _answer(body: str) -> HttpResponse:
    return HttpResponse(200, "OK", Headers((("Content-Type", "application/json"),)), Body(body.encode()))


def test_the_proxy_sends_the_edge_on_and_the_test_sees_what_the_service_answered(upstream: Address) -> None:
    plan = WirePlan((Edit(1, "GET /pet/{petId}", Change(PET_ID, 0)),))
    session = WireSession(plan, API)
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        proxy.wire(session)
        assert _call(proxy.port, "GET", "/v2/pet/7")["target"] == "/v2/pet/7"
        assert _call(proxy.port, "GET", "/v2/pet/7")["target"] == "/v2/pet/0"
        proxy.wire(None)
        assert _call(proxy.port, "GET", "/v2/pet/7")["target"] == "/v2/pet/7"
        exchanges, errors = proxy.log.take()
    assert errors == []

    # The recording holds each request as it reached the service.
    assert [exchange.request.target for exchange in exchanges] == ["/v2/pet/7", "/v2/pet/0", "/v2/pet/7"]
    log = session.log()
    assert log["requests"] == 2 and log["missed"] == [] and log["extras"] == []
    (changed,) = log["changed"]
    assert (changed["position"], changed["operation"]) == (1, "GET /pet/{petId}")
    assert (changed["original"]["target"], changed["sent"]["target"]) == ("/v2/pet/7", "/v2/pet/0")
    assert changed["edits"] == [{"place": PET_ID.to_dict(), "own": "7", "value": 0}]
    assert changed["translated_back"] == 0
    assert json.loads(changed["upstream"]["body"]["text"])["target"] == "/v2/pet/0"


def test_two_way_gives_the_test_its_own_value_and_carries_it_into_later_requests(upstream: Address) -> None:
    plan = WirePlan((Edit(0, "POST /pet", Change(BODY_ID, 0)),), translate_back=True)
    session = WireSession(plan, API)
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        proxy.wire(session)
        first = _call(proxy.port, "POST", "/v2/pet", {"id": 12, "name": "Rex"})
        second = _call(proxy.port, "GET", "/v2/pet/12")
        third = _call(proxy.port, "GET", "/v2/pet/13")
    assert Service.seen == ["POST /v2/pet", "GET /v2/pet/0", "GET /v2/pet/13"]

    # The service got 0 and said so. The test reads its own 12 in both answers.
    assert first["body"] == {"id": 12, "name": "Rex"}
    assert second["target"] == "/v2/pet/0"
    assert third["target"] == "/v2/pet/13"
    log = session.log()
    assert [row["position"] for row in log["changed"]] == [0, 1]
    assert log["changed"][0]["translated_back"] == 1
    assert json.loads(log["changed"][0]["upstream"]["body"]["text"])["body"] == {"id": 0, "name": "Rex"}
    assert log["changed"][1]["edits"] == []
    assert log["changed"][1]["carried"] == [{"place": PET_ID.to_dict(), "own": "12", "value": "0"}]


def test_one_way_leaves_answers_and_later_requests_alone() -> None:
    session = WireSession(WirePlan((Edit(0, "POST /pet", Change(BODY_ID, 0)),)), API)
    first = session.outgoing(_request("POST", "/v2/pet", '{"id": 12}'))
    assert first.sent.body.data == b'{"id": 0}'
    assert session.incoming(first, _answer('{"id": 0}')).body.data == b'{"id": 0}'
    second = session.outgoing(_request("GET", "/v2/pet/12"))
    assert second.sent is second.original and second.entry is None


def test_an_answer_alone_can_be_what_the_proxy_changed() -> None:
    plan = WirePlan((Edit(0, "POST /pet", Change(BODY_ID, 0)),), translate_back=True)
    session = WireSession(plan, API)
    session.incoming(session.outgoing(_request("POST", "/v2/pet", '{"id": 12}')), _answer("{}"))
    later = session.outgoing(_request("GET", "/v2/pet/5"))
    assert session.incoming(later, _answer('{"owner": 0}')).body.data == b'{"owner": 12}'
    assert [(row["position"], row["translated_back"]) for row in session.log()["changed"]] == [(0, 0), (1, 1)]


def test_an_edit_that_finds_no_request_is_missed_and_changes_nothing() -> None:
    plan = WirePlan(
        (
            Edit(0, "GET /pet/{petId}", Change(PET_ID, 0)),
            Edit(1, "POST /pet", Change(Place("body", ("missing",)), 0)),
            Edit(5, "POST /pet", Change(BODY_ID, 0)),
        ),
        extras=(Extra(1, "GET /pet/{petId}"), Extra(6, "POST /pet")),
    )
    session = WireSession(plan, API)
    first = session.outgoing(_request("POST", "/v2/pet", '{"id": 12}'))
    second = session.outgoing(_request("POST", "/v2/pet", '{"id": 12}'))
    session.send_extras(second, lambda request: _answer("{}"))
    assert first.sent is first.original and second.sent is second.original
    log = session.log()
    assert log["changed"] == [] and log["extras"] == []
    assert [(row["position"], row["found"]) for row in log["missed"]] == [
        (0, "POST /pet"),
        (1, "the request has no such value"),
        (1, "POST /pet"),
        (5, "the test sent no request at this place"),
        (6, "the test sent no request at this place"),
    ]


def test_extra_requests_reach_the_service_and_never_the_test(upstream: Address) -> None:
    """Requirement: The hook for twins sends copies of a carrier request that the test never sees."""
    plan = WirePlan(
        extras=(
            Extra(0, "GET /pet/{petId}", (Change(PET_ID, 0),), "edge 0"),
            Extra(0, "GET /pet/{petId}", (Change(PET_ID, -1),), "off point"),
            Extra(0, "GET /pet/{petId}", (), "copy"),
            Extra(0, "GET /pet/{petId}", (Change(Place("query", ("none", 0)), 1),), "no such value"),
        )
    )
    session = WireSession(plan, API)
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        proxy.wire(session)
        assert _call(proxy.port, "GET", "/v2/pet/7")["target"] == "/v2/pet/7"
        assert _call(proxy.port, "GET", "/v2/pet/8")["target"] == "/v2/pet/8"
        exchanges, errors = proxy.log.take()

    # The extra requests come after the answer of the service and before the next request of the test.
    assert Service.seen == ["GET /v2/pet/7", "GET /v2/pet/0", "GET /v2/pet/-1", "GET /v2/pet/7", "GET /v2/pet/8"]
    assert errors == []
    assert [exchange.request.target for exchange in exchanges] == ["/v2/pet/7", "/v2/pet/8"]
    log = session.log()
    assert log["changed"] == []
    assert [(row["position"], row["tag"], row["request"]["target"]) for row in log["extras"]] == [
        (0, "edge 0", "/v2/pet/0"),
        (0, "off point", "/v2/pet/-1"),
        (0, "copy", "/v2/pet/7"),
    ]
    assert all(row["response"]["status"] == 200 for row in log["extras"])
    assert [(row["tag"], row["found"]) for row in log["missed"]] == [("no such value", "the request has no such value")]


def test_an_extra_request_is_a_copy_of_what_the_test_sent_even_when_the_carrier_was_edited() -> None:
    plan = WirePlan(
        (Edit(0, "GET /pet/{petId}", Change(PET_ID, 0)),),
        extras=(Extra(0, "GET /pet/{petId}", (Change(Place("query", ("a", 0)), 2),), "twin"),),
    )
    session = WireSession(plan, API)
    passage = session.outgoing(_request("GET", "/v2/pet/7?a=1"))
    sent: list[str] = []

    def send(request: HttpRequest) -> HttpResponse:
        sent.append(request.target)
        return _answer("{}")

    session.send_extras(passage, send)
    assert passage.sent.target == "/v2/pet/0?a=1"
    assert sent == ["/v2/pet/7?a=2"]


def test_a_failed_extra_request_is_logged_with_its_error() -> None:
    session = WireSession(WirePlan(extras=(Extra(0, "GET /pet/{petId}", (), "twin"),)), API)
    passage = session.outgoing(_request("GET", "/v2/pet/7"))

    def send(request: HttpRequest) -> HttpResponse:
        raise ConnectionResetError("gone")

    session.send_extras(passage, send)
    (row,) = session.log()["extras"]
    assert row["error"] == "gone" and "response" not in row


def test_an_extra_with_no_carrier_answer_counts_as_missed() -> None:
    session = WireSession(WirePlan(extras=(Extra(0, "GET /pet/{petId}", (), "twin"),)), API)
    session.outgoing(_request("GET", "/v2/pet/7"))
    assert [row["tag"] for row in session.log()["missed"]] == ["twin"]


def test_combined_changes_cannot_switch_to_another_operation(upstream: Address) -> None:
    route = Operation("GET", "/org/{org}/pet/{petId}", frozenset())
    other = Operation("GET", "/org/me/pet/all", frozenset())
    api = ApiDescription([route, other], [])
    assert api.match("GET", "/org/me/pet/7") == api.match("GET", "/org/1/pet/all") == route
    changes = Change(Place("path", ("org",)), "me"), Change(PET_ID, "all")
    plan = WirePlan(tuple(Edit(0, route.name, change) for change in changes), True, (Extra(0, route.name, changes),))
    session = WireSession(plan, api)
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        proxy.wire(session)
        _call(proxy.port, "GET", "/org/1/pet/7")
        _call(proxy.port, "GET", "/org/1/pet/8")
    assert Service.seen == ["GET /org/1/pet/7", "GET /org/1/pet/8"]
    assert session.log()["changed"] == []
    assert len(session.log()["missed"]) == 3


@pytest.mark.parametrize("value", ["all", ".", "..", ""])
def test_a_carried_value_cannot_switch_routes(value: str) -> None:
    api = ApiDescription([*API.operations, Operation("GET", "/pet/all", frozenset())], ["/v2"])
    session = WireSession(WirePlan((Edit(0, "POST /pet", Change(BODY_ID, value)),), True), api)
    session.outgoing(_request("POST", "/v2/pet", '{"id":"7"}'))
    assert session.outgoing(_request("GET", "/v2/pet/7")).sent.target == "/v2/pet/7"
    assert session.log()["missed"]
