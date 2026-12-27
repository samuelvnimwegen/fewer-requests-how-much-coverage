from pathlib import Path
from typing import Any

import pytest
from fake_boundary import ADD_PET, FAILING, GET_ORDER, FakeSession, answer, make_recording, request

from lesstests.api_traffic.request_response import Exchange
from lesstests.boundary.boundary_value_trials import (
    KEPT,
    REFUSED,
    SAME_VALUE,
    BoundaryOptions,
    BoundaryStudy,
    KeepRule,
    Trial,
)
from lesstests.boundary.runs import PlanRuns, RunStore
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import Outcome
from lesstests.wire.plan import WirePlan

ALL = [GET_ORDER, ADD_PET, FAILING]


def _run(tmp_path: Path, options: BoundaryOptions, kept: list[str] | None = None) -> tuple[Any, FakeSession]:
    recording = make_recording(tmp_path / "rec") if not (tmp_path / "rec").exists() else Recording(tmp_path / "rec")
    session = FakeSession(recording)
    study = BoundaryStudy(recording, kept or ALL, options)
    with PlanRuns(RunStore(tmp_path / "store"), session.open) as runs:
        return (study, study.run(runs)), session


def _rows(trials: list[Trial]) -> list[tuple[str, Any, str, str]]:
    return [(trial.candidate.place.name, trial.value, trial.verdict, trial.reason) for trial in trials]


def test_one_way_keeps_a_value_only_when_the_test_has_its_recorded_outcome(tmp_path: Path) -> None:
    (study, result), session = _run(tmp_path, BoundaryOptions())

    # Only the two tests that passed in Record have candidates.
    assert {candidate.test for candidate in study.candidates.found} == {GET_ORDER, ADD_PET}
    assert _rows(result.trials) == [
        # The test reads the id of the order it asked for, so an edge in the request alone turns it red.
        ("orderId", 1, REFUSED, KeepRule.RED),
        ("orderId", 10, REFUSED, KeepRule.RED),
        ("id", 0, REFUSED, KeepRule.RED),
        ("id", 1, REFUSED, KeepRule.STATUS_CLASS),
        ("name", "", REFUSED, KeepRule.STATUS_CLASS),
        ("status", "available", KEPT, ""),
        ("status", "sold", SAME_VALUE, ""),
    ]
    statuses = [(trial.recorded_status, trial.status) for trial in result.trials]
    assert statuses == [(200, 200), (200, 200), (200, 200), (200, 500), (200, 400), (200, 200), (None, None)]
    assert [trial.finding for trial in result.trials][3:5] == ["server error on a valid value", "valid value refused"]

    # Six values needed a run. The value that equals the test's own did not.
    trial_runs = [entry for entry in session.ran if entry[2] == 0]
    assert len(trial_runs) == 6 and all(len(plan.edits) == 1 for _, plan, _ in trial_runs)


def test_two_way_keeps_the_edges_a_test_reads_back(tmp_path: Path) -> None:
    """Requirement: With translation back, a test that checks its own value in the answer keeps its edge."""
    (_, result), _ = _run(tmp_path, BoundaryOptions(two_way=True))
    assert _rows(result.trials)[:4] == [
        ("orderId", 1, KEPT, ""),
        ("orderId", 10, KEPT, ""),
        ("id", 0, KEPT, ""),
        ("id", 1, REFUSED, KeepRule.STATUS_CLASS),
    ]
    assert [trial.echo for trial in result.trials[:3]] == ["exact", "exact", "exact"]

    # Each candidate carries its first kept value into the final suite.
    assert [edit.change.value for edit in result.plans[GET_ORDER].edits] == [1]
    assert [(edit.change.place.name, edit.change.value) for edit in result.plans[ADD_PET].edits] == [
        ("id", 0),
        ("status", "available"),
    ]
    assert result.plans[ADD_PET].translate_back and result.plans[FAILING] == WirePlan(translate_back=True)


def test_the_echo_note_tells_a_value_the_service_cut(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    record = next(record for record in recording.records() if record.test.id == ADD_PET)
    study = BoundaryStudy(recording, [ADD_PET], BoundaryOptions(two_way=True))
    name = next(candidate for candidate in study.candidates.found if candidate.place.name == "name")
    session = FakeSession(recording)

    # The store cuts a name to three letters, so `Rexy` does not come back exactly. `Max` does.
    for value, echo, verdict, reason in (("Rexy", "not exact", KEPT, ""), ("Max", "exact", KEPT, "")):
        trial = Trial(name, "listed", value)
        KeepRule(record, two_way=True).judge(trial, session.run(ADD_PET, name.plan(value, True), 0))
        assert (trial.echo, trial.verdict, trial.reason) == (echo, verdict, reason)
    assert trial.finding == ""
    cut = Trial(name, "listed", "Rexy")
    KeepRule(record, two_way=True).judge(cut, session.run(ADD_PET, name.plan("Rexy", True), 0))
    assert cut.finding == "echo not exact"

    # A red test with the same status class and a cut echo is refused for the echo, in two way runs only.
    red = session.run(ADD_PET, name.plan("Rexy", True), 0)
    red.outcome = Outcome.FAILED
    for two_way, reason in ((True, KeepRule.ECHO), (False, KeepRule.RED)):
        trial = Trial(name, "listed", "Rexy")
        KeepRule(record, two_way).judge(trial, red)
        assert (trial.verdict, trial.reason) == (REFUSED, reason)


def test_the_echo_note_skips_a_field_that_holds_the_value_by_chance(tmp_path: Path) -> None:
    study = BoundaryStudy(make_recording(tmp_path / "rec"), [ADD_PET], BoundaryOptions())
    pet_id = next(candidate for candidate in study.candidates.found if candidate.place.name == "id")
    sent = request("POST", "/v2/pet", {"id": 7})

    def echo(recorded: Any, new: Any) -> str:
        return KeepRule._echo(Exchange(sent, answer(200, recorded)), pet_id, answer(200, new), 0)

    # The field of the candidate decides. Other fields with the same value say nothing.
    mirror = {"id": 7, "category": {"id": 7}, "code": 7}
    assert echo(mirror, {"id": 0, "category": {"id": 7}, "code": 7}) == "exact"
    assert echo(mirror, {"id": 9, "category": {"id": 0}, "code": 0}) == "not exact"
    assert echo({"pet": {"id": 7}, "code": 7}, {"pet": {"id": 0}, "code": 7}) == "exact"

    # Without such a field any place may carry the value, and an answer that did not move proves nothing.
    assert echo({"code": 7, "message": "7"}, {"code": 7, "message": "7"}) == ""
    assert echo({"code": 7, "message": "7"}, {"code": 7, "message": "0"}) == "exact"
    assert echo({"code": 7, "message": "7"}, {"code": 7, "message": "3"}) == "not exact"
    assert echo({"code": 1}, {"code": 0}) == ""


def test_the_final_runs_check_every_kept_test_with_all_kept_values(tmp_path: Path) -> None:
    (study, result), session = _run(tmp_path, BoundaryOptions(two_way=True, final_runs=3))
    finals = [(test, index) for test, _, index in session.ran if index > 0]
    assert finals == [(test, index) for test in ALL for index in (1, 2, 3)]
    assert {test: len(runs) for test, runs in result.finals.items()} == dict.fromkeys(ALL, 3)
    assert result.finals[ADD_PET][0].plan == result.plans[ADD_PET]
    assert result.unsafe(study.records) == {}
    assert result.made == len(session.ran)

    # A final run with another outcome or other statuses makes its test unsafe.
    result.finals[FAILING][2].outcome = Outcome.PASSED
    result.finals[GET_ORDER][1].exchanges.clear()
    result.finals[ADD_PET][0].wire["missed"] = [{}]
    assert result.unsafe(study.records) == {
        FAILING: "outcome",
        GET_ORDER: "answer statuses",
        ADD_PET: "not applied",
    }


def test_a_second_run_reads_the_store_and_starts_no_service(tmp_path: Path) -> None:
    (_, first), session = _run(tmp_path, BoundaryOptions())
    (study, second), idle = _run(tmp_path, BoundaryOptions())
    assert session.opened == 1 and first.made == 6 + 9
    assert (idle.opened, idle.ran, second.made) == (0, [], 0)
    assert _rows(second.trials) == _rows(first.trials)
    budget = study.budget(RunStore(tmp_path / "store"))
    assert budget == {
        "kept_tests": 3,
        "candidates": 4,
        "values_to_try": 6,
        "trial_runs_in_store": 6,
        "final_runs_at_most": 9,
        "seconds_per_run": 5.0,
        "estimated_seconds_at_most": 45,
    }

    # Another budget shares the runs of the tests both keep.
    (_, smaller), shared = _run(tmp_path, BoundaryOptions(), [ADD_PET])
    assert shared.opened == 0 and len(smaller.trials) == 5


def test_random_values_repeat_with_the_seed_and_differ_between_seeds(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")

    def values(seed: int) -> list[Any]:
        return [trial.value for trial in BoundaryStudy(recording, ALL, BoundaryOptions(seed=seed)).trials]

    assert values(1) == values(1) and values(1) != values(2)
    study = BoundaryStudy(recording, ALL, BoundaryOptions(seed=1))
    assert [trial.limit for trial in study.trials] == ["random"] * 4
    order, _, _, status = values(1)
    assert 1 <= order <= 10 and status in ("available", "sold")
    assert BoundaryOptions(seed=3, two_way=True).arm == "Random values, seed 3, two way"
    assert BoundaryOptions().arm == "Boundary"


def test_a_kept_test_the_recording_does_not_hold_stops_the_study(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    with pytest.raises(ValueError, match="suite.Gone.test"):
        BoundaryStudy(recording, [GET_ORDER, "suite.Gone.test"], BoundaryOptions())


def test_unknown_limits_and_unsafe_path_values_are_reported_without_trials(tmp_path: Path) -> None:
    import json

    recording = make_recording(tmp_path / "rec")
    spec = Path(recording.meta()["spec"])
    raw = json.loads(spec.read_text())
    path = raw["paths"]["/store/order/{orderId}"]["get"]["parameters"][0]
    path.clear()
    path.update(name="orderId", **{"in": "path"}, type="string", enum=["", ".", "..", "a/b?é"])
    raw["paths"]["/pet"]["post"]["parameters"][0]["schema"]["properties"]["name"]["pattern"] = "^X"
    spec.write_text(json.dumps(raw))
    study = BoundaryStudy(recording, ALL, BoundaryOptions())
    assert [t.value for t in study.trials if t.candidate.test == GET_ORDER] == ["a/b?é"]
    assert not [t for t in study.trials if t.candidate.place.name == "name"]
    assert len(study.skipped) == 2
    path.pop("enum")
    spec.write_text(json.dumps(raw))
    study = BoundaryStudy(recording, [GET_ORDER], BoundaryOptions())
    assert [t.value for t in study.trials] == ["5"]


def test_a_report_cannot_use_an_incompatible_reset_policy(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    recording.write_meta({**recording.meta(), "reset": "every class"})
    with pytest.raises(ValueError, match="reset before every test"):
        BoundaryStudy(recording, ALL, BoundaryOptions())


def test_no_random_null_or_fallback_for_an_unresolved_rule(tmp_path: Path) -> None:
    import json

    recording = make_recording(tmp_path / "rec")
    spec = Path(recording.meta()["spec"])
    raw = json.loads(spec.read_text())
    raw["paths"]["/pet"]["post"]["parameters"][0]["schema"] = {"$ref": "#/missing"}
    spec.write_text(json.dumps(raw))
    for seed in (None, 42):
        study = BoundaryStudy(recording, [ADD_PET], BoundaryOptions(seed=seed))
        assert not study.trials
        assert len(study.skipped) == 3


def test_a_partial_length_skip_is_visible(tmp_path: Path) -> None:
    import json

    recording = make_recording(tmp_path / "rec")
    spec = Path(recording.meta()["spec"])
    raw = json.loads(spec.read_text())
    name = raw["paths"]["/pet"]["post"]["parameters"][0]["schema"]["properties"]["name"]
    name.update(minLength=1, maxLength=10**30)
    spec.write_text(json.dumps(raw))
    study = BoundaryStudy(recording, [ADD_PET], BoundaryOptions())
    assert [t.value for t in study.trials if t.candidate.place.name == "name"] == ["R"]
    assert list(study.skipped.values()) == ["text exceeds 8192 characters"]
