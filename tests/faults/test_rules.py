import gzip
import json
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest

from lesstests.api_traffic.api_specification import ApiDescription, Operation
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.faults.fault_injection_conditions import CaseRule, RequestValues, TrueValue
from lesstests.faults.fault_injector import ProxyFault
from lesstests.faults.fault_types import FaultFamily
from lesstests.faults.run_fault_injection import FaultPlan, FaultRun, FaultSession, FaultTrial
from lesstests.subject.java import JavaTest, JvmSettings, Outcome, RunResult

API = ApiDescription([Operation("POST", "/loans", frozenset())], [])
REQUEST = RequestValues((("amount", 1000), ("fixed", True)))


def _family(path: tuple[str | None, ...], change: str, rule: CaseRule | None) -> FaultFamily:
    return FaultFamily("POST /loans", None, 200, path, change, rule)


def _exchange(answer: Any, request: bytes = b"") -> Exchange:
    """Build one call of the fake service.

    Returns:
        Its exchange.
    """
    response = HttpResponse(200, "", Headers(), Body(json.dumps(answer).encode()))
    return Exchange(HttpRequest("POST", "/loans", Headers(), Body(request)), response)


@pytest.mark.parametrize(
    "request_body",
    [
        b"",
        b"not json",
        b"[" * 100_000,
        b"\xff",
        b"[1000]",
        b'{"amount": 1000}',
        b'{"amount": 1000, "fixed": 1}',
        b'{"amount": 999, "fixed": true}',
        b'{"amount": "1000", "fixed": true}',
        b'{"loan": {"amount": 1000, "fixed": true}}',
    ],
)
def test_request_rule_leaves_other_cases_alone(request_body: bytes) -> None:
    """Requirement: A request without every top level value of the rule keeps the answer and the fault armed."""
    fault = ProxyFault(API, _family(("total",), "wrong value.number", REQUEST))
    other = _exchange({"total": 5}, request_body)
    assert fault.apply(other) is other.response
    assert not fault.applied
    allowed = _exchange({"total": 5}, b'{"name": "x", "fixed": true, "amount": 1000.0}')
    assert json.loads(fault.apply(allowed).body.data) == {"total": 6}
    assert fault.hit and fault.hit.exchange is allowed
    assert fault.apply(allowed) is allowed.response


def test_request_rule_limits_a_status_change() -> None:
    """Requirement: A rule on request values also limits a family that changes the status."""
    fault = ProxyFault(API, _family((), "status", REQUEST))
    assert fault.apply(_exchange({}, b'{"amount": 1}')).status == 200
    assert fault.apply(_exchange({}, b'{"amount": 1000, "fixed": true}')).status == 400
    value = ProxyFault(API, _family((), "status", TrueValue(200)))
    assert value.apply(_exchange({})).status == 200
    assert not value.applied


def test_true_value_rule_changes_every_place_of_the_path() -> None:
    """Requirement: One place with the true value allows the answer and every place of the path changes."""
    fault = ProxyFault(API, _family((None, "state"), "wrong value.string", TrueValue("loan.active")))
    for answer in ([{"state": "loan.closed"}], [{"other": "loan.active"}], [{"state": True}], []):
        skipped = _exchange(answer)
        assert fault.apply(skipped) is skipped.response
    response = fault.apply(_exchange([{"state": "loan.closed"}, {"state": "loan.active"}]))
    assert json.loads(response.body.data) == [{"state": "changed"}, {"state": "changed"}]
    assert fault.hit and len(fault.hit.edits) == 2


@pytest.mark.parametrize(
    ("true", "answer", "allowed"),
    [
        (1200, {"amount": 1200.0}, True),
        (1200, {"amount": 1200.5}, False),
        (1, {"amount": True}, False),
        (None, {"amount": None}, True),
        (0, {"amount": None}, False),
    ],
)
def test_true_value_compares_json_values(true: Any, answer: Any, allowed: bool) -> None:
    """Requirement: A number equals the same number in another spelling and never a boolean or null."""
    fault = ProxyFault(API, _family(("amount",), "missing field", TrueValue(true)))
    fault.apply(_exchange(answer))
    assert fault.applied == allowed


def test_no_rule_changes_the_first_match() -> None:
    """Requirement: A family without a rule ignores the request and is saved without a rule key."""
    family = _family(("total",), "wrong value.number", None)
    fault = ProxyFault(API, family)
    assert json.loads(fault.apply(_exchange({"total": 1}, b"not json")).body.data) == {"total": 2}
    assert "rule" not in family.to_dict()
    assert FaultFamily.from_dict(family.to_dict()) == family
    ruled = _family(("total",), "wrong value.number", REQUEST)
    assert ruled.whole == family
    assert ruled != family


def test_plan_keeps_rules(tmp_path: Path) -> None:
    """Requirement: A saved plan gives each rule back, and a plan saved before rules existed still loads."""
    families = [
        _family(("total",), "wrong value.number", REQUEST),
        _family(("state",), "missing field", TrueValue("loan.active")),
        _family((), "status", None),
    ]
    plan = FaultPlan(str(tmp_path), 25, 3, {}, [FaultTrial(f, ["loans.a"]) for f in families], {}, None, {"loans.a": 1})
    path = tmp_path / "plan.json"
    plan.save(path)
    saved = json.loads(path.read_text())
    assert [trial["family"].get("rule") for trial in saved["trials"]] == [
        {"request": {"amount": 1000, "fixed": True}},
        {"true_value": "loan.active"},
        None,
    ]
    assert FaultPlan.load(path) == plan
    for trial in saved["trials"]:
        trial["family"].pop("rule", None)
    path.write_text(json.dumps(saved))
    assert [trial.family for trial in FaultPlan.load(path).trials] == [family.whole for family in families]


@pytest.mark.parametrize(
    "raw",
    [{}, None, [], {"skip_first": 2}, {"request": {"a": 1}, "true_value": 1}, {"request": {}}, {"request": [1]}],
)
def test_only_one_known_rule_kind_loads(raw: Any) -> None:
    """Requirement: Only a missing rule key means no rule, and anything but one valid kind is refused."""
    row = _family((), "status", None).to_dict()
    assert FaultFamily.from_dict(row).rule is None
    with pytest.raises(ValueError, match="rule"):
        FaultFamily.from_dict({**row, "rule": raw})
    assert not hasattr(TrueValue(1), "__dict__") and not hasattr(REQUEST, "__dict__")


def test_booleans_differ_from_numbers_at_every_depth() -> None:
    """Requirement: A boolean inside an object or a list never equals a number."""
    rule = CaseRule.from_dict({"request": {"x": [{"y": True}]}})
    assert rule.allows({"x": [{"y": True}], "more": 1}, ())
    assert not rule.allows({"x": [{"y": 1}]}, ())
    assert not rule.allows({"x": [{"y": True, "z": 1}]}, ())
    assert TrueValue([{"y": 1}]).allows(None, [[{"y": 1.0}]])
    assert not TrueValue([{"y": True}]).allows(None, [[{"y": 1}]])
    assert not TrueValue([1]).allows(None, [[1, 2]])


def test_numbers_compare_by_exact_value(tmp_path: Path) -> None:
    """Requirement: A number is read exactly from a request and a rule, and is saved as a JSON number."""
    fault = ProxyFault(API, _family(("total",), "wrong value.number", RequestValues((("x", 0.1),))))
    fault.apply(_exchange({"total": 1}, b'{"x": 0.10000000000000001}'))
    assert not fault.applied
    fault.apply(_exchange({"total": 1}, b'{"x": 1e-1}'))
    assert fault.applied
    big = ProxyFault(API, _family(("total",), "wrong value.number", RequestValues((("x", 9007199254740993),))))
    big.apply(_exchange({"total": 1}, b'{"x": 9007199254740992.0}'))
    assert not big.applied
    big.apply(_exchange({"total": 1}, b'{"x": 9007199254740993.0}'))
    assert big.applied
    trial = FaultTrial(_family(("total",), "wrong value.number", TrueValue(0.1)), ["loans.a"])
    path = tmp_path / "plan.json"
    FaultPlan(str(tmp_path), 25, 3, {}, [trial], {}, 2.5, {"loans.a": 1.25}).save(path)
    assert '"true_value": 0.1\n' in path.read_text()
    assert FaultPlan.load(path).trials == [trial]
    path.write_text(path.read_text().replace('"true_value": 0.1\n', '"true_value": 0.10000000000000001\n'))
    with pytest.raises(ValueError, match="Cannot keep the number 0.10000000000000001 exactly"):
        FaultPlan.load(path)


def test_request_body_is_strict_json_after_gzip() -> None:
    """Requirement: A body with NaN is no JSON, and a gzip body is decoded before the rule reads it."""
    family = _family(("total",), "wrong value.number", RequestValues((("x", 1),)))
    fault = ProxyFault(API, family)
    for body in (b'{"x": 1, "extra": NaN}', b'{"x": 1, "extra": -Infinity}', gzip.compress(b'{"x": 1}')):
        fault.apply(_exchange({"total": 1}, body))
        assert not fault.applied
    packed = _exchange({"total": 1}, gzip.compress(b'{"x": 1}'))
    packed = replace(packed, request=replace(packed.request, headers=Headers((("Content-Encoding", "GZIP"),))))
    assert json.loads(fault.apply(packed).body.data) == {"total": 2}
    broken = replace(packed, request=replace(packed.request, body=Body(b"not gzip")))
    unread = ProxyFault(API, family)
    assert unread.apply(broken) is broken.response
    assert not unread.applied


def test_only_matching_places_change() -> None:
    """Requirement: A place whose value has another type is no part of a wrong value family and stays."""
    fault = ProxyFault(API, _family((None, "v"), "wrong value.number", TrueValue(1)))
    response = fault.apply(_exchange([{"v": "active"}, {"v": 1}, {"v": 7}]))
    assert json.loads(response.body.data) == [{"v": "active"}, {"v": 2}, {"v": 8}]


def test_run_counts_what_the_proxy_sent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: A family row counts the first fault runs in which the proxy changed a reply and sent it."""
    family = _family(("total",), "wrong value.number", REQUEST)
    unfit = _family(("total",), "wrong value.number", RequestValues((("amount", 5),)))
    trials = [FaultTrial(family, ["loans.a"]), FaultTrial(unfit, ["loans.a"]), FaultTrial(family, ["loans.b"])]
    plan = FaultPlan(str(tmp_path / "rec"), 25, 3, {}, trials, {}, 1, {"loans.a": 1, "loans.b": 1})
    connection = MagicMock()
    connection.settings = JvmSettings()
    connection.proxy.log.take.return_value = ([], [])
    runner = Mock()

    def run(test: JavaTest) -> RunResult:
        fault = connection.proxy.arm.call_args.args[0]
        exchange = _exchange({"total": 5}, b'{"amount": 1000, "fixed": true}')
        request = replace(exchange.request, headers=Headers((("X-Lesstests-Execution", fault.execution),)))
        fault.apply(replace(exchange, request=request))
        fault.sent = fault.applied

        # The client of loans.b gets the changed reply and writes no receipt for it.
        receipt = [fault.receipt] if fault.observe or test.id == "loans.a" else []
        evidence = Path(connection.settings.properties["lesstests.evidence"])
        evidence.write_text("\n".join([*receipt, "finished"]) + "\n")
        return RunResult(Outcome.PASSED, 1, 0)

    runner.run.side_effect = run
    session = FaultSession(connection, runner, API, tmp_path, True)
    FaultRun(plan, tmp_path / "out").run(lambda: nullcontext(session), False, "identity")
    rows = json.loads((tmp_path / "out" / "kills.json").read_text())["families"]
    assert [(row["verdict"], row["changed_answers"]) for row in rows] == [
        ("not caught by the sampled tests", 1),
        ("unresolved", 0),
        ("unresolved", 1),
    ]
    pairs = json.loads((tmp_path / "out" / "family-3.json").read_text())["loans.b"]
    assert pairs["sent"] and pairs["edits"] and not pairs["applied"] and pairs["verdict"] == "not applied"
    assert rows[0]["family"]["rule"] == {"request": {"amount": 1000, "fixed": True}}
    assert "Family 2: unresolved, 0 changed answers" in capsys.readouterr().out


def test_exact_numbers_stay_inside_rules(tmp_path: Path) -> None:
    """Requirement: A plan number outside a rule loads as before, and a rule refuses NaN and the infinities."""
    trial = FaultTrial(_family(("total",), "missing field", TrueValue(7)), ["loans.a"])
    path = tmp_path / "plan.json"
    FaultPlan(str(tmp_path), 25, 3, {}, [trial], {}, 2.5, {"loans.a": 1.25}).save(path)
    saved = path.read_text()
    path.write_text(saved.replace('"reset_seconds": 2.5', '"reset_seconds": 0.10000000000000001'))
    plan = FaultPlan.load(path)
    assert plan.reset_seconds == 0.1 and plan.trials == [trial]
    for constant in ("NaN", "Infinity", "-Infinity", '[1, {"x": NaN}]'):
        path.write_text(saved.replace('"true_value": 7', f'"true_value": {constant}'))
        with pytest.raises(ValueError, match="Cannot keep the number"):
            FaultPlan.load(path)
    with pytest.raises(ValueError, match="Cannot keep the number nan"):
        CaseRule.from_dict({"request": {"x": float("nan")}})


def test_true_value_reads_reply_numbers_exactly() -> None:
    """Requirement: A rule compares a reply number that a float cannot hold, and no other family edits that reply."""
    exchange = _exchange({})
    data = b'{"v":9007199254740993.0,"w":1.5}'
    exchange = replace(exchange, response=replace(exchange.response, body=Body(data)))
    near = ProxyFault(API, _family(("v",), "missing field", TrueValue(9007199254740992)))
    assert near.apply(exchange) is exchange.response
    fault = ProxyFault(API, _family(("v",), "missing field", TrueValue(9007199254740993)))
    assert fault.apply(exchange).body.data == b'{"w":1.5}'
    other = ProxyFault(API, _family(("w",), "wrong value.number", TrueValue(1.5)))
    assert other.apply(exchange).body.data == b'{"v":9007199254740993.0,"w":2.5}'
    for family in (_family(("v",), "missing field", None), _family(("v",), "wrong value.number", TrueValue(1))):
        plain = ProxyFault(API, family)
        assert plain.apply(exchange) is exchange.response
        assert not plain.applied


def test_unknown_request_encoding_keeps_the_fault_armed() -> None:
    """Requirement: A request that names an encoding the tool can't decode never fits a request rule."""
    fault = ProxyFault(API, _family(("total",), "wrong value.number", RequestValues((("x", 1),))))
    coded = _exchange({"total": 1}, b'{"x": 1}')
    coded = replace(coded, request=replace(coded.request, headers=Headers((("Content-Encoding", "br"),))))
    assert fault.apply(coded) is coded.response
    assert not fault.applied
    assert json.loads(fault.apply(_exchange({"total": 1}, b'{"x": 1}')).body.data) == {"total": 2}


def test_deep_rule_is_refused() -> None:
    """Requirement: A rule nested deeper than the limit stops the load with a clear error."""
    deep: Any = 1
    for _ in range(600):
        deep = {"x": deep}
    for raw in ({"request": deep}, {"true_value": [deep]}):
        with pytest.raises(ValueError, match="nests deeper than 8 levels"):
            CaseRule.from_dict(raw)
    nested: Any = 1
    for _ in range(7):
        nested = [nested]
    rule = CaseRule.from_dict({"request": {"x": nested}})
    assert rule.allows({"x": nested}, ()) and json.dumps(rule.to_dict())


def test_plan_values_outside_a_rule_load_as_before(tmp_path: Path) -> None:
    """Requirement: Only the content of a rule is read exactly, with or without rules in the plan."""
    for rule in (None, TrueValue(7)):
        trial = FaultTrial(_family(("total",), "missing field", rule), ["loans.a"])
        path = tmp_path / "plan.json"
        FaultPlan(str(tmp_path), 25, 3, {}, [trial], {}, 2.5, {"loans.a": 1.25}).save(path)
        text = path.read_text().replace('"status": 200', '"status": 200.0')
        path.write_text(text.replace('"reset_seconds": 2.5', '"reset_seconds": 1e99999999999999999999'))
        plan = FaultPlan.load(path)
        assert plan.trials == [trial] and type(plan.trials[0].family.status) is float
        assert plan.reset_seconds == float("inf")
        plan.save(path)
        assert '"status": 200.0' in path.read_text()
    path.write_text(path.read_text().replace('"true_value": 7', '"true_value": 1e99999999999999999999'))
    with pytest.raises(ValueError, match="Cannot keep the number"):
        FaultPlan.load(path)


def test_huge_reply_number_passes_through() -> None:
    """Requirement: A reply number that no decimal can hold leaves the reply unchanged and the fault armed."""
    exchange = _exchange({})
    data = b'{"v":1,"w":1e99999999999999999999}'
    exchange = replace(exchange, response=replace(exchange.response, body=Body(data)))
    fault = ProxyFault(API, _family(("v",), "wrong value.number", TrueValue(1)))
    assert fault.apply(exchange) is exchange.response
    assert not fault.applied


@pytest.mark.parametrize(
    ("codings", "allowed"),
    [
        ((("Content-Encoding", "identity"), ("content-encoding", "br")), False),
        ((("Content-Encoding", "identity, br"),), False),
        ((("Content-Encoding", "gzip"), ("Content-Encoding", "gzip")), False),
        ((("Content-Encoding", "identity"), ("Content-Encoding", " Identity ")), True),
    ],
)
def test_every_content_encoding_header_counts(codings: tuple[tuple[str, str], ...], allowed: bool) -> None:
    """Requirement: All content encoding headers are read in order before a request rule reads the body."""
    fault = ProxyFault(API, _family(("total",), "wrong value.number", RequestValues((("x", 1),))))
    coded = _exchange({"total": 1}, b'{"x": 1}')
    fault.apply(replace(coded, request=replace(coded.request, headers=Headers(codings))))
    assert fault.applied == allowed


def test_depth_limit_counts_containers() -> None:
    """Requirement: Eight containers load, nine do not, and an unknown rule gives a clear error."""
    eight: Any = []
    for _ in range(7):
        eight = [eight]
    assert CaseRule.from_dict({"true_value": eight}) == TrueValue(eight)
    with pytest.raises(ValueError, match="nests deeper than 8 levels"):
        CaseRule.from_dict({"true_value": [eight]})
    with pytest.raises(ValueError, match="exactly one of request, true_value, not {'bad': 1.5}"):
        CaseRule.from_dict({"bad": 1.5})
    with pytest.raises(ValueError, match="exactly one of"):
        CaseRule.from_dict({"bad": float("nan")})
