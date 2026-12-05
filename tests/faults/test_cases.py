import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from lesstests.cli import main
from lesstests.faults.cases import ChosenValues
from lesstests.faults.plan import FaultPlan
from lesstests.faults.rules import RequestValues, TrueValue
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import JavaTest, Outcome

# Only test d has a fee, so a rule on the fee allows every answer in which the fee can be changed.
ANSWERS: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "a": ({"amount": 1000, "clientId": 7, "name": "x"}, {"total": 1000, "state": "loan.active", "resourceId": 1}),
    "b": ({"amount": 2000, "clientId": 8, "name": "y"}, {"total": 2000, "state": "loan.active", "resourceId": 2}),
    "c": ({"amount": 2000, "clientId": 9, "name": "z"}, {"total": 2000, "state": "loan.closed", "version": 3}),
    "d": (
        {"amount": 3000, "clientId": 9, "name": "w"},
        {"total": 3000, "state": "loan.closed", "fee": 5, "version": 4},
    ),
}


def _record(folder: Path, changed: dict[str, dict[str, Any]] | None = None, subject: str | None = None) -> Recording:
    """Record one loan request per test, with some answers replaced.

    Returns:
        The recording.
    """
    folder.mkdir(parents=True, exist_ok=True)
    spec = folder / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/loans": {"post": {}}}}))
    recording = Recording(folder / "recording")
    recording.write_meta({"spec": str(spec)} | ({"subject": subject} if subject else {}))
    for name, (request, answer) in ANSWERS.items():
        answer = (changed or {}).get(name, answer)
        response = HttpResponse(200, "", Headers(), Body(json.dumps(answer).encode()))
        exchange = Exchange(HttpRequest("POST", "/loans", Headers(), Body(json.dumps(request).encode())), response)
        recording.save(RecordedTest(JavaTest("loans", name), Outcome.PASSED, 1, [exchange]))
    return recording


def _draw(tmp_path: Path, first: Recording, second: Recording, cases: int = 100, seed: int = 25) -> FaultPlan:
    """Draw case families through the command line.

    Returns:
        The plan loaded from the saved schedule.
    """
    path = tmp_path / "plan.json"
    arguments = ["fault-plan", "--recording", str(first.folder), "--size", "2", "--seed", str(seed), "--out", str(path)]
    main([*arguments, "--cases", str(cases), "--healthy", str(second.folder)])
    return FaultPlan.load(path)


def _receivers(plan: FaultPlan) -> dict[tuple[Any, ...], list[str]]:
    """List the case families by rule.

    Returns:
        The receivers per rule and changed field.
    """
    rows = {}
    for trial in plan.trials:
        if (rule := trial.family.rule) is not None:
            value = rule.values if isinstance(rule, RequestValues) else rule.value if isinstance(rule, TrueValue) else 0
            rows[type(rule).__name__, value, trial.family.path[-1]] = trial.tests
    return rows


def test_chosen_values() -> None:
    """Requirement: Ids, dates, texts and names of the subject never enter a rule."""
    chosen = ChosenValues(frozenset({"version"}))
    body = {"amount": 5, "fixed": True, "name": "x", "loanId": 3, "id": 1, "submittedOnDate": 4, "version": 2, "x": []}
    assert chosen.of_request(body) == (("amount", 5), ("fixed", True))
    assert chosen.of_request([1]) == ()
    stamped = {"accountUuid": 5, "createdAt": 6, "lastModified": 1, "timestamp": 2, "GUID": 3, "updated": 7, "rate": 4}
    assert chosen.of_request(stamped) == (("rate", 4),)
    assert not chosen.true_value(("createdAt",), 5) and not chosen.true_value(("account_uuid", "total"), 5)
    assert chosen.of_request({"rate": Decimal("2.5"), "odd": Decimal("0.10000000000000001")}) == (("rate", 2.5),)
    assert ChosenValues().of_request({"version": 2, "expectedDisbursementDate": 1}) == (("version", 2),)
    assert chosen.true_value(("items", None, "total"), 2.5)
    assert chosen.true_value(("state",), "loan.active")
    for path, value in [
        (("state",), "active"),
        (("state",), "My name."),
        (("flag",), True),
        (("total", None), 5),
        ((), 5),
        (("timeline", "total"), 5),
        (("officeId",), 5),
        (("version",), 5),
    ]:
        assert not chosen.true_value(path, value)


def test_draw_keeps_narrow_rules_with_their_receivers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: A drawn rule allows a part of the answers in which its field can be changed."""
    plan = _draw(tmp_path, _record(tmp_path / "one"), _record(tmp_path / "two"))
    rows = _receivers(plan)
    values = {key[:2]: tests for key, tests in rows.items() if key[0] == "TrueValue"}
    assert values == {
        ("TrueValue", 1000): ["loans.a"],
        ("TrueValue", 2000): ["loans.b", "loans.c"],
        ("TrueValue", 3000): ["loans.d"],
        ("TrueValue", "loan.active"): ["loans.a", "loans.b"],
        ("TrueValue", "loan.closed"): ["loans.c", "loans.d"],
        ("TrueValue", 3): ["loans.c"],
        ("TrueValue", 4): ["loans.d"],
    }
    requests = {key[1]: tests for key, tests in rows.items() if key[0] == "RequestValues"}
    hits = {1000: {"loans.a"}, 2000: {"loans.b", "loans.c"}, 3000: {"loans.d"}}

    # A field that only some answers have narrows the receivers further, such as the id of the resource.
    for values, tests in requests.items():
        assert len(values) == 1 and values[0][0] == "amount" and set(tests) <= hits[values[0][1]]
    assert len(requests) >= 2
    assert all(key[2] not in {"fee", "resourceId"} or key[0] == "RequestValues" for key in rows)
    assert all(trial.family.change != "status" for trial in plan.trials if trial.family.rule)
    assert sum(trial.family.rule is None for trial in plan.trials) == 2
    assert plan.trials[0].family.rule is not None and plan.trials[1].family.rule is None
    report = json.loads(capsys.readouterr().out)["case_families"]
    assert report["rejected"]["no narrowing"] >= 1
    assert report["sampled"] == len(rows) == sum(report["drawn"].values())
    assert report["stability_checked_against"] == [str((tmp_path / "two" / "recording").resolve())]


def test_no_rule_on_a_field_that_only_its_own_case_has(tmp_path: Path) -> None:
    """Requirement: A rule that fits one answer of four is rejected when only that answer has the field."""
    for seed in range(8):
        rows = _receivers(_draw(tmp_path, _record(tmp_path / "one"), _record(tmp_path / "two"), seed=seed))
        assert not any(key[2] == "fee" for key in rows)
        assert ("RequestValues", (("amount", 3000),), "fee") not in rows

        # The case is not lost when its first field is the fee. Another field of the same answer gets its try.
        assert any(key[:2] == ("RequestValues", (("amount", 3000),)) for key in rows)


def test_unstable_value_is_rejected(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: A rule must fit the same answers of every test in the other healthy recording."""
    other = _record(tmp_path / "two", {"b": {"total": 2500, "state": "loan.active", "resourceId": 2}})
    rows = _receivers(_draw(tmp_path, _record(tmp_path / "one"), other))
    assert ("TrueValue", 2000, "total") not in rows
    assert rows["TrueValue", 1000, "total"] == ["loans.a"]
    assert json.loads(capsys.readouterr().out)["case_families"]["rejected"]["not stable"] >= 1


def test_split_seed_and_subject_names(tmp_path: Path) -> None:
    """Requirement: The draw splits over both rule kinds, repeats with its seed and leaves out names of the subject."""
    first, second = _record(tmp_path / "one"), _record(tmp_path / "two")
    plan = _draw(tmp_path, first, second, cases=2)
    assert sorted(type(trial.family.rule).__name__ for trial in plan.trials if trial.family.rule) == [
        "RequestValues",
        "TrueValue",
    ]
    assert plan == _draw(tmp_path, first, second, cases=2)
    assert FaultPlan.build(first, 2, 25, 3, 2, [second]) == plan
    assert any(
        _draw(tmp_path, first, second, seed=seed).trials != _draw(tmp_path, first, second).trials for seed in (1, 2)
    )
    named = _draw(tmp_path, _record(tmp_path / "three", subject="fineract"), second)
    assert ("TrueValue", 3, "version") in _receivers(_draw(tmp_path, first, second))
    assert ("TrueValue", 3, "version") not in _receivers(named)
    assert ("TrueValue", 1000, "total") in _receivers(named)


def test_cases_need_another_recording(tmp_path: Path) -> None:
    """Requirement: No case family is drawn without a second healthy recording, and a plan without cases needs none."""
    recording = _record(tmp_path / "one")
    path = tmp_path / "plan.json"
    arguments = ["fault-plan", "--recording", str(recording.folder), "--size", "2", "--out", str(path)]
    with pytest.raises(ValueError, match="at least one other healthy recording"):
        main([*arguments, "--cases", "4"])
    assert not path.exists()
    main(arguments)
    plan = FaultPlan.load(path)
    assert len(plan.trials) == 2 and plan.cases == {}
    saved = json.loads(path.read_text())
    assert list(saved) == [
        "recording",
        "seed",
        "test_limit",
        "population",
        "trials",
        "inventory",
        "reset_seconds",
        "times",
        "report",
        "first_20",
    ]
    assert '"cases"' not in path.read_text() and "case_families" not in path.read_text()


def test_another_recording_must_give_real_evidence(tmp_path: Path) -> None:
    """Requirement: The recording of the draw, another set of tests or a failed test never checks a rule."""
    first, second = _record(tmp_path / "one"), _record(tmp_path / "two")
    alias = tmp_path / "alias"
    alias.symlink_to(first.folder, target_is_directory=True)
    for folder in (first.folder, alias):
        with pytest.raises(ValueError, match="is the recording of the draw"):
            FaultPlan.build(first, 2, 25, 3, 4, [Recording(folder)])
    (second.tests_folder / "loans.b.json").unlink()
    with pytest.raises(ValueError, match="does not hold the same tests"):
        FaultPlan.build(first, 2, 25, 3, 4, [second])
    empty = Recording(tmp_path / "empty" / "recording")
    empty.tests_folder.mkdir(parents=True)
    with pytest.raises(ValueError, match="does not hold the same tests"):
        FaultPlan.build(first, 2, 25, 3, 4, [empty])
    third = _record(tmp_path / "three")
    broken = next(record for record in third.records() if record.test.id == "loans.a")
    broken.errors.append("proxy failure")
    third.save(broken)
    failed = next(record for record in third.records() if record.test.id == "loans.c")
    failed.outcome = Outcome.FAILED
    third.save(failed)
    rows = _receivers(_draw(tmp_path, first, third))
    assert rows["TrueValue", 2000, "total"] == ["loans.b"]
    assert rows["TrueValue", "loan.active", "state"] == ["loans.b"]
    assert not any({"loans.a", "loans.c"} & set(tests) for tests in rows.values())
    assert ("TrueValue", 1000, "total") not in rows


def test_a_value_that_moves_between_calls_is_not_stable(tmp_path: Path) -> None:
    """Requirement: A rule must hit the same calls of a test in every recording, not only as many."""

    def record(folder: Path, totals: tuple[int, int]) -> Recording:
        recording = _record(folder)
        calls = [
            Exchange(
                HttpRequest("POST", "/loans", Headers(), Body(json.dumps({"clientId": client}).encode())),
                HttpResponse(200, "", Headers(), Body(json.dumps({"total": total, "state": "loan.open"}).encode())),
            )
            for client, total in zip((10, 20), totals, strict=True)
        ]
        recording.save(RecordedTest(JavaTest("loans", "e"), Outcome.PASSED, 1, calls))
        return recording

    moved = _receivers(_draw(tmp_path, record(tmp_path / "one", (1, 2)), record(tmp_path / "two", (2, 1))))
    assert ("TrueValue", 1, "total") not in moved and ("TrueValue", 2, "total") not in moved
    assert moved["TrueValue", 1000, "total"] == ["loans.a"]
    same = _receivers(_draw(tmp_path, record(tmp_path / "three", (1, 2)), record(tmp_path / "four", (1, 2))))
    assert same["TrueValue", 1, "total"] == same["TrueValue", 2, "total"] == ["loans.e"]


def test_negative_cases_are_refused(tmp_path: Path) -> None:
    """Requirement: A number of case families below zero stops the command line and the builder."""
    first, second = _record(tmp_path / "one"), _record(tmp_path / "two")
    arguments = ["fault-plan", "--recording", str(first.folder), "--size", "2", "--out", str(tmp_path / "plan.json")]
    with pytest.raises(SystemExit) as refused:
        main([*arguments, "--cases", "-1", "--healthy", str(second.folder)])
    assert refused.value.code == 2
    with pytest.raises(ValueError, match="must be 0 or more"):
        FaultPlan.build(first, 2, 25, 3, -1, [second])


def test_cases_leave_the_whole_operation_trials_alone(tmp_path: Path) -> None:
    """Requirement: Adding case families changes no family and no receiver of the whole operation draw."""
    first, second = _record(tmp_path / "one"), _record(tmp_path / "two")
    for seed in range(6):
        plain = FaultPlan.build(first, 5, seed, 1)
        mixed = FaultPlan.build(first, 5, seed, 1, 8, [second])
        assert [trial for trial in mixed.trials if trial.family.rule is None] == plain.trials
        assert all(len(trial.tests) == 1 for trial in mixed.trials)
    limited = [FaultPlan.build(first, 5, seed, 1, 8, [second]) for seed in range(6)]
    picks = {tuple(t.tests) for plan in limited for t in plan.trials if t.family.rule == TrueValue("loan.active")}
    assert picks == {("loans.a",), ("loans.b",)}


def test_report_tells_a_shortfall(tmp_path: Path) -> None:
    """Requirement: The report gives the asked and missing case families and counts the kinds of its own prefix."""
    plan = FaultPlan.build(_record(tmp_path / "one"), 2, 25, 3, 100, [_record(tmp_path / "two")])
    found = sum(trial.family.rule is not None for trial in plan.trials)
    report = plan.report()["case_families"]
    assert 0 < found < 100
    assert (report["asked"], report["missing"], report["sampled"]) == (100, 100 - found, found)
    assert sum(report["drawn"].values()) == found
    prefix = plan.report(3)["case_families"]
    assert (prefix["asked"], prefix["missing"], prefix["sampled"]) == (100, 100 - found, 2)
    assert prefix["drawn"] == {"request": 1, "true_value": 1}


def test_equal_numbers_are_one_case_and_every_field_gets_a_try(tmp_path: Path) -> None:
    """Requirement: Two spellings of a number give one rule, and a case survives a first field that fails a check."""

    def record(folder: Path) -> Recording:
        recording = _record(folder)
        for name, total in (("e", "1e23"), ("f", "100000000000000000000000"), ("g", "5")):
            body = Body(b'{"total": %s, "state": "loan.open", "only": 1}' % total.encode())
            request = HttpRequest("POST", "/loans", Headers(), Body(b'{"rate": %s}' % total.encode()))
            exchange = Exchange(request, HttpResponse(200, "", Headers(), body))
            recording.save(RecordedTest(JavaTest("loans", name), Outcome.PASSED, 1, [exchange]))
        return recording

    first, second = record(tmp_path / "one"), record(tmp_path / "two")
    for seed in range(6):
        trials = _draw(tmp_path, first, second, seed=seed).trials
        big = [t for t in trials if isinstance(t.family.rule, TrueValue) and t.family.rule.value in (1e23, 10**23)]

        # A float this large has no wrong number change, so that change only reaches the test with the integer.
        assert len(big) == 1 and big[0].tests in (["loans.e", "loans.f"], ["loans.f"])
        rates = [t for t in trials if isinstance(t.family.rule, RequestValues) and t.family.rule.values[0][0] == "rate"]
        assert len(rates) == 2 and {"loans.g"} in [set(trial.tests) for trial in rates]
        assert all(set(trial.tests) <= {"loans.e", "loans.f"} or trial.tests == ["loans.g"] for trial in rates)
        assert _draw(tmp_path, first, second, cases=2, seed=seed).report()["case_families"]["missing"] == 0
