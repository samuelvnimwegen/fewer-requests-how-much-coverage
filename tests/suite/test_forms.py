from urllib.parse import urlencode

import pytest

from lesstests.select.selection import CoverBudget
from lesstests.suite.display import Display
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker


def _pick(*data: bytes) -> SuitePicker:
    names = [str(i) for i in range(len(data))]
    return SuitePicker(
        SuiteRecording(
            names,
            dict.fromkeys(names, "passed"),
            [Call(t, "POST", "/pets", 200, body) for t, body in zip(names, data, strict=True)],
        )
    )


def _part(name: bytes, body: bytes, file: bool = False) -> bytes:
    extra = b'; filename="sample.dat"' if file else b""
    return b'--xyz\r\nContent-Disposition: form-data; name="' + name + b'"' + extra + b"\r\n\r\n" + body + b"\r\n"


def test_form_fields_use_json_paths_and_the_same_mode_rule_for_strings() -> None:
    picker = _pick(
        b"main=one&type=small",
        b"main=two&type=large",
        b'{"main":"one","type":"small"}',
        b'{"main":"two","type":"large"}',
    )
    assert picker.per_test["0"] == picker.per_test["2"]
    assert picker.per_test["1"] == picker.per_test["3"]
    assert picker.families(picker.tests)["modes"] == 2
    assert len(picker.pick(CoverBudget()).tests) == 2


def test_repeated_values_empty_and_escaped_names() -> None:
    picker = _pick(b"main=two", urlencode([("main", "two"), ("a.b[]", ""), ("type", "a + b"), ("type", "b")]).encode())
    assert picker.pick(CoverBudget()).tests == ["1"]
    assert ("fields", "POST /pets", r".a\.b\[\]") in picker.target.items
    assert ("modes", "POST /pets", ".type", '"a + b"') in picker.target.items
    assert ("modes", "POST /pets", ".type", '"b"') in picker.target.items


def test_form_strings_are_not_coerced_to_json_numbers_or_booleans() -> None:
    picker = _pick(b"check=true&type=1", b"check=false&type=2")
    modes = {item[2:] for item in picker.target.items if item[0] == "modes"}
    assert modes == {(".type", '"1"'), (".type", '"2"')}


def test_multipart_files_only_contribute_a_field_and_file_presence() -> None:
    a = _part(b"type", b"alpha") + b"--xyz--\r\n"
    b = _part(b"type", b"") + _part(b"type", b"private\x00content", True) + b"--xyz--\r\n"
    picker = _pick(a, b)
    assert picker.pick(CoverBudget()).tests == ["1"]
    assert {item[2:] for item in picker.target.items if item[0] in {"fields", "modes"}} == {
        (".type",),
        (".type[file]",),
    }


@pytest.mark.parametrize(
    "body",
    [
        b"plain text",
        b"some arbitrary = text",
        b"not=form&missing",
        b"q=%xx",
        b"q=%ff",
        b"q=a\nmore=data",
        b'{"field": "a=b"} broken',
        _part(b"type", b"abc"),
        _part(b"type", b"abc") + b"--wrong--\r\n",
        b"=value&name=x",
        _part(b"", b"abc") + b"--xyz--\r\n",
        _part(b"type", b"abc").replace(b'name="type"', b"name*") + b"--xyz--\r\n",
        (_part(b"type", b"abc") + b"--xyz--\r\n").replace(b"xyz", b"x;z"),
        pytest.param(_part(b"type", b"abc") * 1025 + b"--xyz--\r\n", id="more than 1024 parts"),
        pytest.param(b"q=" + b"x" * (8 * 1024 * 1024 - 1), id="over 8 MiB"),
    ],
)
def test_other_or_incomplete_bodies_give_no_partial_form_items(body: bytes) -> None:
    assert _pick(body).families(["0"]) == {"operation": 1, "status": 1}


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ("email=a@b.com&password=p!ss$1", {".email", ".password"}),
        ("url=https://x.y/z?q=1&title=a", {".url", ".title"}),
        ("next=/home?tab=2", {".next"}),
        ("user[email]=a@b.com&user[tags][]=x", {r".user\[email\]", r".user\[tags\]\[\]"}),
        ('payload={"text":"a=b"}&x=1', {".payload", ".x"}),
        ("token=abc/def==&name=José", {".token", ".name"}),
        ("date=2026-12-26T10:00:00Z", {".date"}),
    ],
)
def test_forms_can_hold_raw_characters_in_a_value(body: str, fields: set[str]) -> None:
    """Requirement: A client such as `curl -d` sends the text as typed, and its fields still count."""
    items = _pick(body.encode()).target.items
    assert {item[2] for item in items if item[0] == "fields"} == fields


def test_a_raw_value_follows_the_mode_rule() -> None:
    modes = {item[2:] for item in _pick(b"type=a:b", b"type=a/b").target.items if item[0] == "modes"}
    assert modes == {(".type", '"a:b"'), (".type", '"a/b"')}


@pytest.mark.parametrize(
    "body",
    [
        b"name=John Doe",
        b"a=1&b=2 means both",
        b"id=1,name=Rex",
        b"a=x@y;b=2",
        b"cn=John,ou=People,dc=example",
        b"https://x.y/?a=1&b=2",
        b"a=1&amp;b=x@y",
        b"{user(id=1){name}}",
        b"FOO=/bar\n",
        b"a=10%&b=x@y",
        b"a=x@y&b",
        b"a=\xff@",
        b"a=\x00@",
        b"[a=1",
        b"YQ==",
        b"aGVsbG8gd29ybGQ=",
        b"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc=",
    ],
)
def test_text_that_is_no_form_gives_no_fields(body: bytes) -> None:
    """Requirement: Prose, lists, URLs, code and base64 never become field names."""
    assert "fields" not in _pick(body).families(["0"])


def test_multipart_large_upload_still_contributes_its_name_and_file_presence() -> None:
    picker = _pick(_part(b"asset", b"x" * (9 * 1024 * 1024), True) + b"--xyz--")
    assert picker.families(["0"])["fields"] == 2


def test_multipart_no_partial_items_on_a_bad_later_header() -> None:
    invalid = _part(b"main", b"data") + b"--xyz\r\nWrong: value\r\n\r\nmore\r\n--xyz--\r\n"
    assert _pick(invalid).families(["0"]) == {"operation": 1, "status": 1}


@pytest.mark.parametrize(
    "preamble", [b"\r\n", b"Multipart upload\r\n\r\n", b"--note\r\n", b"start\r\n--note\r\nmore\r\n"]
)
def test_multipart_can_start_after_a_short_preamble(preamble: bytes) -> None:
    body = preamble + _part(b"photo", b"binary", True) + b"--xyz--\r\n"
    picker = _pick(body)
    assert {item[2] for item in picker.target.items if item[0] == "fields"} == {".photo", ".photo[file]"}


def test_multipart_requires_a_boundary_line_near_the_start() -> None:
    body = _part(b"photo", b"binary", True) + b"--xyz--\r\n"
    for prefix in (b"text", b"x" * 1023 + b"\r\n"):
        assert _pick(prefix + body).families(["0"]) == {"operation": 1, "status": 1}


def test_an_xml_attribute_is_only_an_xml_field() -> None:
    picker = _pick(b"<x a='b'/>")
    assert picker.families(["0"]) == {"operation": 1, "status": 1, "fields": 1}
    assert ("fields", "POST /pets", "xml:/x/@a") in picker.target.items


def test_multipart_matches_the_whole_boundary_line() -> None:
    body = _part(b"photo", b"one\r\n--xyzLong\r\ntwo", True) + b"--xyz--\r\n"
    for boundary in (b"xyz", b"two words"):
        picker = _pick(body.replace(b"--xyz", b"--" + boundary))
        assert picker.families(["0"])["fields"] == 2


def test_multipart_epilogue_cannot_contribute_another_form() -> None:
    body = _part(b"photo", b"data", True) + b"--xyz--\r\n"
    fake = (_part(b"fake", b"text") + b"--xyz--\r\n").replace(b"--xyz", b"--other")
    assert _pick(body + fake).families(["0"]) == {"operation": 1, "status": 1}


def test_multipart_mixed_keeps_only_the_outer_field() -> None:
    mixed = b'--xyzInner\r\nContent-Disposition: attachment; filename="a.txt"\r\n\r\ntext\r\n--xyzInner--'
    body = _part(b"photos", mixed).replace(b"\r\n\r\n", b"\r\nContent-Type: multipart/mixed; boundary=xyzInner\r\n\r\n")
    picker = _pick(body + b"\r\n--xyz--\r\n")
    assert {item[2] for item in picker.target.items if item[0] == "fields"} == {".photos"}


@pytest.mark.parametrize(
    "header",
    [
        b'name="access-token"',
        b"NAME*=UTF-8'en'access%2Dtoken",
        b'name*0="access-"; name*1="token"',
        b'name="access\\-token"',
    ],
)
def test_the_counted_name_is_one_of_the_names_used_to_hide(header: bytes) -> None:
    body = b"--xyz\r\nContent-Disposition: form-data; " + header + b"\r\n\r\ntext\r\n--xyz--\r\n"
    assert ("fields", "POST /pets", ".access-token") in _pick(body).target.items
    assert "text" in Display(_pick(body).recording).values
