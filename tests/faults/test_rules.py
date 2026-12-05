import json
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from lesstests.faults.faults import FaultFamily, ProxyFault
from lesstests.faults.rules import CaseRule, RequestValues, TrueValue
from lesstests.faults.run import FaultPlan, FaultRun, FaultSession, FaultTrial
from lesstests.http.api import ApiDescription, Operation
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse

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
    with pytest.raises(ValueError, match="Unknown case rule: skip_first"):
        CaseRule.from_dict({"skip_first": 2})


def test_run_counts_changed_answers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: A family row tells a run that changed nothing from a change that no test noticed."""
    family = _family(("total",), "wrong value.number", REQUEST)
    trials = [FaultTrial(family, ["loans.a", "loans.b"]) for _ in range(3)]
    plan = FaultPlan(str(tmp_path / "rec"), 25, 3, {}, trials, {}, 1, {"loans.a": 1, "loans.b": 1})
    session = Mock(spec=FaultSession)
    session.pair.side_effect = [
        {"verdict": "passed", "applied": True},
        {"verdict": "passed", "applied": True},
        {"verdict": "passed", "applied": True},
        {"verdict": "not applied", "applied": False},
        {"verdict": "not applied", "applied": False, "excluded": "no receipt"},
        {"verdict": "not applied", "applied": False},
    ]
    FaultRun(plan, tmp_path / "out").run(lambda: nullcontext(session), False, "identity")
    rows = json.loads((tmp_path / "out" / "kills.json").read_text())["families"]
    assert [(row["verdict"], row["changed_answers"]) for row in rows] == [
        ("not caught by the sampled tests", 2),
        ("unresolved", 1),
        ("unresolved", 0),
    ]
    assert rows[0]["family"]["rule"] == {"request": {"amount": 1000, "fixed": True}}
    assert "Family 3: unresolved, 0 changed answers" in capsys.readouterr().out
