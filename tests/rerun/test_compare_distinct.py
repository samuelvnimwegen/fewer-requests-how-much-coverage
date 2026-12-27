from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.rerun.compare import AnswerFields, Call


def _exchange(query: str, data: bytes = b"{}") -> Exchange:
    request = HttpRequest("GET", f"/api?{query}", Headers(), Body())
    return Exchange(request, HttpResponse(200, "OK", Headers(), Body(data)))


def test_one_query_value_does_not_turn_into_two_pairs() -> None:
    assert Call.of(_exchange("a=x%26b%3Dy")) != Call.of(_exchange("b=y&a=x"))
    assert Call.of(_exchange("a%3Db=x")) != Call.of(_exchange("a=b%3Dx"))
    assert Call.of(_exchange("a=%ff")) != Call.of(_exchange("a=%fe"))
    assert Call.of(_exchange("a=x%20y&b=")) == Call.of(_exchange("b&a=x+y"))


def test_a_literal_key_does_not_hide_a_nested_field_or_a_list_index() -> None:
    before = _exchange("", b'{"a.b":1,"a":{"b":2},"x[0]":true,"x":[false]}')
    after = _exchange("", b'{"a.b":3,"a":{"b":2},"x[0]":false,"x":[false]}')
    assert len(AnswerFields.of(before)) == 4
    assert len(AnswerFields.changed(before, after)) == 2
    assert AnswerFields.general("$.x[0]") == "$.x[]"


def test_noise_in_a_list_does_not_hide_a_number_in_a_field_name() -> None:
    base = _exchange("", b'{"a[12]":0,"a":[0]}')
    other = _exchange("", b'{"a[12]":1,"a":[1]}')
    fields = {AnswerFields.general(path) for path in AnswerFields.changed(base, other)}
    assert fields == {"$.a[]", r"$.a\[12\]"}


def test_the_escape_in_a_field_name_is_also_escaped() -> None:
    data = _exchange("", rb'{"a\\.b":1,"a.b":2,"a\\":{"b":3}}')
    assert set(AnswerFields.of(data)) == {r"$.a\\\.b", r"$.a\.b", r"$.a\\.b"}
