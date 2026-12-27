import gzip
import json
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription, Operation
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.wire.plan import Place
from lesstests.wire.rewrite import RequestValues, Swap, Swaps, WireText

API = ApiDescription(
    [
        Operation("GET", "/pet/{petId}", frozenset()),
        Operation("GET", "/pet/findByStatus", frozenset()),
        Operation("POST", "/user/{username}/pets/{petId}", frozenset()),
    ],
    ["/v2"],
)
JSON = Headers((("Content-Type", "application/json"),))


def _request(method: str, target: str, body: str = "", headers: Headers = JSON) -> HttpRequest:
    return HttpRequest(method, target, headers, Body(body.encode()))


def _answer(body: str, content_type: str = "application/json", *extra: tuple[str, str]) -> Exchange:
    headers = Headers((("Content-Type", content_type), ("Content-Length", str(len(body))), *extra))
    return Exchange(_request("GET", "/v2/pet/1"), HttpResponse(200, "OK", headers, Body(body.encode())))


def test_places_list_query_path_and_body_values() -> None:
    body = '{"id": 7, "tags": [{"name": "cute"}], "sold": false, "owner": null, "photos": []}'
    values = RequestValues.of(_request("POST", "/v2/user/ann/pets/7?dry=1&tag=a&tag=b%20c", body), API)
    assert values.label == "POST /user/{username}/pets/{petId}"
    assert values.places() == {
        Place("query", ("dry", 0)): "1",
        Place("query", ("tag", 0)): "a",
        Place("query", ("tag", 1)): "b c",
        Place("path", ("username",)): "ann",
        Place("path", ("petId",)): "7",
        Place("body", ("id",)): 7,
        Place("body", ("tags", 0, "name")): "cute",
        Place("body", ("sold",)): False,
        Place("body", ("owner",)): None,
    }


def test_a_request_without_an_operation_has_no_path_values_and_a_label_of_its_own() -> None:
    values = RequestValues.of(_request("DELETE", "/v2/store/inventory/999?force=yes"), API)
    assert values.operation is None
    assert values.label == "DELETE /store/inventory/999"
    assert list(values.places()) == [Place("query", ("force", 0))]


def test_a_fixed_route_wins_so_its_last_part_is_no_value() -> None:
    values = RequestValues.of(_request("GET", "/v2/pet/findByStatus?status=sold"), API)
    assert values.places() == {Place("query", ("status", 0)): "sold"}


def test_a_body_counts_as_json_only_with_a_json_content_type() -> None:
    plain = Headers((("Content-Type", "text/plain"),))
    assert RequestValues.of(_request("GET", "/v2/pet/1", '{"id": 1}', plain), API).places() == {
        Place("path", ("petId",)): "1"
    }
    assert Place("body", ("id",)) not in RequestValues.of(_request("GET", "/v2/pet/1", '{"id": '), API).places()


def test_replace_changes_one_value_and_keeps_every_other_byte() -> None:
    body = '{ "id": 7,\n  "name": "Rex",  "tags": [ {"name": "cute"} ] }'
    values = RequestValues.of(_request("POST", "/v2/user/ann/pets/7?dry=1&tag=a&tag=b%20c", body), API)

    def target(place: Place, value: Any) -> str:
        changed = values.replace(place, value)
        assert changed is not None and changed.body == values.request.body
        return changed.target

    assert target(Place("query", ("tag", 1)), "x y&z") == "/v2/user/ann/pets/7?dry=1&tag=a&tag=x%20y%26z"
    assert target(Place("query", ("dry", 0)), 0) == "/v2/user/ann/pets/7?dry=0&tag=a&tag=b%20c"
    assert target(Place("path", ("petId",)), 0) == "/v2/user/ann/pets/0?dry=1&tag=a&tag=b%20c"
    assert target(Place("path", ("username",)), "a/b") == "/v2/user/a%2Fb/pets/7?dry=1&tag=a&tag=b%20c"
    assert target(Place("path", ("username",)), "") == "/v2/user//pets/7?dry=1&tag=a&tag=b%20c"
    changed = values.replace(Place("body", ("tags", 0, "name")), "")
    assert changed is not None and changed.target == values.request.target
    assert changed.body.data.decode() == '{ "id": 7,\n  "name": "Rex",  "tags": [ {"name": ""} ] }'
    changed = values.replace(Place("body", ("id",)), "é")
    assert changed is not None and json.loads(changed.body.data)["id"] == "é"
    assert values.replace(Place("body", ("missing",)), 1) is None
    assert values.replace(Place("query", ("tag", 2)), 1) is None
    assert values.replace(Place("path", ("orderId",)), 1) is None


def test_text_form_and_type_of_a_replaced_value() -> None:
    assert [WireText.of(value) for value in ("a", 1, 1.5, True, None)] == ["a", "1", "1.5", "true", "null"]
    assert WireText.like("old", 5) == "5"
    assert WireText.like(3, "5") == 5
    assert WireText.like(3, "abc") == "abc"
    assert WireText.like(3, "") == ""
    assert WireText.like(False, "true") is True


def test_an_answer_gets_the_own_value_back_wherever_it_holds_the_sent_one() -> None:
    swaps = Swaps()
    swaps.add(Swap("petId", "999", 0))
    body = '{"id": 0, "name": "0", "quantity": 0, "code": 10, "tags": [0, null]}'
    answer, count = swaps.answer(_answer(body, "application/json", ("ETag", "x")))
    assert count == 4
    assert answer.body.data.decode() == '{"id": 999, "name": "999", "quantity": 999, "code": 10, "tags": [999, null]}'
    assert answer.headers.get("ETag") is None and answer.headers.get("Content-Length") is None


def test_the_swap_with_the_same_field_name_wins() -> None:
    swaps = Swaps()
    swaps.add(Swap("id", 5, 0))
    swaps.add(Swap("quantity", 3, 0))
    swaps.add(Swap("name", "Rex", ""))
    answer, count = swaps.answer(_answer('{"id": 0, "quantity": 0, "petId": 0, "name": "", "status": ""}'))
    assert count == 5
    assert json.loads(answer.body.data) == {"id": 5, "quantity": 3, "petId": 5, "name": "Rex", "status": "Rex"}


def test_an_untouched_answer_stays_the_same_object() -> None:
    swaps = Swaps()
    exchange = _answer('{"id": 1}')
    assert swaps.answer(exchange) == (exchange.response, 0)
    swaps.add(Swap("id", 7, 7))
    swaps.add(Swap("id", 5, 0))
    assert swaps.answer(exchange) == (exchange.response, 0)
    assert swaps.answer(_answer("id 0", "text/plain")) == (_answer("id 0", "text/plain").response, 0)


def test_a_gzip_answer_is_translated_and_goes_on_unpacked() -> None:
    swaps = Swaps()
    swaps.add(Swap("id", 5, 0))
    packed = gzip.compress(b'{"id": 0}')
    headers = Headers((("Content-Type", "application/json"), ("Content-Encoding", "gzip")))
    exchange = Exchange(_request("GET", "/v2/pet/1"), HttpResponse(200, "OK", headers, Body(packed)))
    answer, count = swaps.answer(exchange)
    assert (answer.body.data, count) == (b'{"id": 5}', 1)
    assert answer.headers.get("Content-Encoding") is None


def test_an_xml_answer_gets_the_own_value_back_in_whole_elements_only() -> None:
    swaps = Swaps()
    swaps.add(Swap("name", "Tom & Co", ""))
    swaps.add(Swap("id", 12, 1))
    body = '<Pet><id>1</id><name></name><tag kind="1">1</tag><photo>11</photo></Pet>'
    answer, count = swaps.answer(_answer(body, "application/xml"))
    assert count == 3
    assert answer.body.data.decode() == (
        '<Pet><id>12</id><name>Tom &amp; Co</name><tag kind="1">12</tag><photo>11</photo></Pet>'
    )


def test_a_later_request_goes_on_with_the_sent_value_where_it_carries_the_own_one() -> None:
    swaps = Swaps()
    swaps.add(Swap("id", 12, 0))
    body = '{"petId": 12, "note": "12", "quantity": 120}'
    values = RequestValues.of(_request("GET", "/v2/pet/12?id=12&size=12", body), API)
    request, rows = swaps.forward(values, {Place("query", ("size", 0))})
    assert request.target == "/v2/pet/0?id=0&size=12"
    assert json.loads(request.body.data) == {"petId": 0, "note": "0", "quantity": 120}
    assert [row["place"]["location"] for row in rows] == ["query", "path", "body", "body"]
    assert rows[2] == {"place": {"location": "body", "path": ["petId"]}, "own": 12, "value": 0}
    assert Swaps().forward(values, set()) == (values.request, [])


def test_a_trailing_slash_does_not_move_the_path_slot() -> None:
    api = ApiDescription([Operation("GET", "/pet/{name}/", frozenset())], ["/v2"])
    values = RequestValues.of(_request("GET", "/v2/pet/a%20b/?keep=a+b"), api)
    name = Place("path", ("name",))
    assert values.places()[name] == "a b"
    changed = values.replace(name, "🐶/?#%+ ")
    assert changed and changed.target == "/v2/pet/%F0%9F%90%B6%2F%3F%23%25%2B%20/?keep=a+b"
    assert RequestValues.of(changed, api).places()[name] == "🐶/?#%+ "


def test_a_changed_body_drops_stale_entity_headers_and_has_the_right_length() -> None:
    headers = Headers((*JSON.pairs, ("Content-Length", "8"), ("Digest", "old")))
    values = RequestValues.of(_request("POST", "/pet", '{"id":7}', headers), API)
    changed = values.replace(Place("body", ("id",)), 123)
    assert changed and changed.headers.get("Content-Length") == str(len(changed.body.data))
    assert changed.headers.get("Digest") is None
