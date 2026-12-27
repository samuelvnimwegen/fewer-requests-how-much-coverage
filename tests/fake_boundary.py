import json
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.boundary.runs import PlanRun
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome
from lesstests.wire.plan import WirePlan
from lesstests.wire.session import WireSession

JSON = Headers((("Content-Type", "application/json"),))
SPEC: dict[str, Any] = {
    "swagger": "2.0",
    "basePath": "/v2",
    "paths": {
        "/store/order/{orderId}": {
            "get": {
                "parameters": [{"in": "path", "name": "orderId", "type": "integer", "minimum": 1, "maximum": 10}],
                "responses": {"200": {}, "404": {}},
            }
        },
        "/pet": {
            "post": {
                "parameters": [
                    {
                        "in": "body",
                        "name": "body",
                        "schema": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "integer"},
                                "name": {"type": "string"},
                                "status": {"type": "string", "enum": ["available", "sold"]},
                            },
                        },
                    }
                ],
                "responses": {"200": {}, "400": {}},
            }
        },
    },
}
GET_ORDER = "suite.Store.getOrder"
ADD_PET = "suite.Pet.addPet"
FAILING = "suite.Pet.failing"


def request(method: str, target: str, body: Any = None) -> HttpRequest:
    data = json.dumps(body).encode() if body is not None else b""
    return HttpRequest(method, target, JSON, Body(data))


def answer(status: int, body: Any) -> HttpResponse:
    return HttpResponse(status, "", JSON, Body(json.dumps(body).encode()))


def service(sent: HttpRequest) -> HttpResponse:
    """A tiny store: orders 1 to 10 exist, and a pet needs a name of at most 5 letters, which it cuts to 3."""
    if sent.method == "GET":
        order = sent.target.rsplit("/", 1)[-1]
        if order.isdigit() and 1 <= int(order) <= 10:
            return answer(200, {"id": int(order), "petId": 1})
        return answer(404, {"code": 1})
    pet = json.loads(sent.body.data)
    if not pet.get("name"):
        return answer(400, {"message": "name is empty"})
    if pet.get("id") == 1:
        return answer(500, {"message": "boom"})
    return answer(200, {**pet, "name": pet["name"][:3]})


def passes(test: str, exchanges: list[Exchange]) -> Outcome:
    """The assertions of the three tests, on the answers as the test sees them."""
    seen = json.loads(exchanges[0].response.body.data)
    if test == GET_ORDER:
        return Outcome.PASSED if exchanges[0].response.status == 200 and seen["id"] == 5 else Outcome.FAILED
    if test == ADD_PET:
        return Outcome.PASSED if exchanges[0].response.status == 200 and seen["id"] == 7 else Outcome.FAILED
    return Outcome.FAILED


def make_recording(folder: Path) -> Recording:
    recording = Recording(folder)
    folder.mkdir(parents=True)
    (folder / "spec.json").write_text(json.dumps(SPEC))
    recording.write_meta(
        {
            "subject": "petstore",
            "spec": str(folder / "spec.json"),
            "project": str(folder / "source"),
            "tests": 3,
            "started": "2026-12-09T10:00:00+00:00",
            "finished": "2026-12-09T10:00:15+00:00",
        }
    )
    sent = {
        GET_ORDER: request("GET", "/v2/store/order/5"),
        ADD_PET: request("POST", "/v2/pet", {"id": 7, "name": "Rex", "status": "sold"}),
        FAILING: request("POST", "/v2/pet", {"id": 8, "name": "Bo"}),
    }
    for test, first in sent.items():
        exchanges = [Exchange(first, service(first))]
        recording.save(RecordedTest(JavaTest.from_id(test), passes(test, exchanges), 1.0, exchanges))
    return recording


class FakeSession:
    """Sends the recorded requests of a test through a real wire session to the tiny store."""

    def __init__(self, recording: Recording) -> None:
        self.records = {record.test.id: record for record in recording.records()}
        self.api = ApiDescription.load(Path(recording.meta()["spec"]))
        self.ran: list[tuple[str, WirePlan, int]] = []
        self.opened = 0

    @contextmanager
    def open(self) -> Generator["FakeSession", None, None]:
        self.opened += 1
        yield self

    def run(self, test: str, plan: WirePlan, index: int) -> PlanRun:
        self.ran.append((test, plan, index))
        session = WireSession(plan, self.api)
        exchanges = []
        for recorded in self.records[test].exchanges:
            passage = session.outgoing(recorded.request)
            exchanges.append(Exchange(passage.sent, session.incoming(passage, service(passage.sent))))
        return PlanRun(test, plan, index, passes(test, exchanges), 1.0, 2.5, exchanges, [], session.log())
