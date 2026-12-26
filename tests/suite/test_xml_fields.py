import gzip

import pytest

from lesstests.select.selection import CoverBudget
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker


def _picker(*bodies: bytes, is_request: bool = False) -> SuitePicker:
    names = [str(i) for i in range(len(bodies))]
    calls = [
        Call(t, "POST", "/pets", 200, body if is_request else b"", b"" if is_request else body)
        for t, body in zip(names, bodies, strict=True)
    ]
    return SuitePicker(SuiteRecording(names, dict.fromkeys(names, "passed"), calls))


@pytest.mark.parametrize("is_request", [False, True])
def test_extra_xml_element_or_attribute_needs_its_own_test(is_request: bool) -> None:
    picker = _picker(
        b"<pets><pet>one</pet></pets>",
        b"<pets><pet>two</pet><pet>three</pet><count>2</count></pets>",
        gzip.compress(b'<pets><pet id="important">four</pet></pets>'),
        is_request=is_request,
    )
    family = "fields" if is_request else "answer"
    assert picker.pick(CoverBudget()).tests == ["1", "2"]
    assert {item[2] for item in picker.target.items if item[0] == family} == {
        "xml:/pets/pet",
        "xml:/pets/count",
        "xml:/pets/pet/@id",
    }


def test_hal_xml_paths_keep_namespace_identity_and_fold_prefixes() -> None:
    picker = _picker(
        b'<resource xmlns:a="urn:a"><a:link a:rel="one"/></resource>',
        b'<resource xmlns:b="urn:a"><b:link b:rel="two"/></resource>',
        b'<resource xmlns:b="urn:b"><b:link b:rel="two"/></resource>',
        b'{"_links":{"link":{"rel":"two"}}}',
    )
    assert picker.per_test["0"] == picker.per_test["1"]
    assert picker.per_test["0"] != picker.per_test["2"]
    assert len(picker.pick(CoverBudget()).tests) == 3


@pytest.mark.parametrize(
    "body",
    [
        b"<!DOCTYPE pets [<!ENTITY x 'test'>]><pets><pet>&x;</pet></pets>",
        '<!DOCTYPE pets SYSTEM "file:///missing"><pets><pet/></pets>'.encode("utf-16"),
        b"<pets><pet></pets>",
        b"<html><body><p>other</p></body></html>",
        b"<pets><pet/>" + b" " * 1048576 + b"</pets>",
        b"<pets>" * 100 + b"</pets>" * 100,
        b'<?xml version="1.0" encoding="unknown"?><pets><pet/></pets>',
    ],
)
def test_unsupported_bodies_never_leave_partial_paths(body: bytes) -> None:
    assert _picker(body).families(["0"]) == {"operation": 1, "status": 1}


def test_xml_attribute_and_element_names_are_distinct_and_positions_fold() -> None:
    picker = _picker(b'<a b="x"><b/><b/></a>', b"<a><b/></a>", b"<a><b/><b/></a>")
    assert picker.pick(CoverBudget()).tests == ["0"]
    assert picker.per_test["1"] == picker.per_test["2"]


def test_names_and_namespaces_cannot_forge_another_path() -> None:
    picker = _picker(
        b'<a xmlns="http://example.test/x"><b/></a>',
        b'<a xmlns="http:~1~1example.test~1x"><b/></a>',
        b'{"a":{"b":"value"}}',
    )
    assert picker.pick(CoverBudget()).tests == ["0", "1", "2"]
