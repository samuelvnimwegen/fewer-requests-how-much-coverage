from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.traffic import Readbacks, Request
from lesstests.rerun.compare import AnswerFields


def _call(method: str, target: str, given: bytes, received: bytes) -> Exchange:
    request = HttpRequest(method, target, Headers(), Body(given))
    return Exchange(request, HttpResponse(200, "OK", Headers(), Body(received)))


def test_compare_keeps_fractional_digits_and_the_kind_of_number() -> None:
    first = _call("GET", "/", b"", b'{"a":1.0000000000000001,"b":1e401,"c":1.0,"d":1.00}')
    other = _call("GET", "/", b"", b'{"a":1.0000000000000000,"b":2e401,"c":1,"d":1e0}')
    assert AnswerFields.changed(first, other) == {"$.a", "$.b", "$.c"}


def test_readback_requires_the_same_decimal_even_outside_float_precision() -> None:
    first = _call("POST", "/x", b'{"a":0.10000000000000001,"b":0.10,"c":1.0}', b'{"resourceId":1}')
    other = _call("GET", "/x/1", b"", b'{"a":0.1,"b":1e-1,"c":1}')
    assert list(Readbacks().items([Request(first, "POST /x"), Request(other, "GET /x/{id}")])) == [("/x", "b")]


def test_masking_sent_values_keeps_the_existing_decimal_spelling() -> None:
    call = _call("POST", "/x", b'{"a":1.2300,"b":1e-8}', b"")
    assert Request(call, "POST /x").sent == {"1.23", "1e-08"}
