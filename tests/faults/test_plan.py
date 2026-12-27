import json
from pathlib import Path

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.cli import main
from lesstests.faults.run_fault_injection import FaultPlan
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome


def _record(tmp_path: Path, operations: list[str], targets: list[str]) -> Path:
    """Record four passing tests with the same responses.

    Returns:
        The folder containing the recording.
    """
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {path: {"get": {}} for path in operations}}))
    recording = Recording(tmp_path / "recording")
    recording.write_meta({"spec": str(spec)})
    response = HttpResponse(200, "", Headers(), Body())
    exchanges = [Exchange(HttpRequest("GET", target, Headers(), Body()), response) for target in targets]
    for index in range(4):
        recording.save(RecordedTest(JavaTest("pets", str(index)), Outcome.PASSED, 1, exchanges))
    return recording.folder


def _draw(folder: Path, seed: int, size: int, limit: int = 1) -> FaultPlan:
    """Draw families through the command line.

    Returns:
        The plan loaded from the saved schedule.
    """
    path = folder.parent / "plan.json"
    main(
        [
            "fault-plan",
            "--recording",
            str(folder),
            "--seed",
            str(seed),
            "--size",
            str(size),
            "--test-limit",
            str(limit),
            "--out",
            str(path),
        ]
    )
    return FaultPlan.load(path)


def test_independent_receivers(tmp_path: Path) -> None:
    """Requirement: The first receiver can have the same index as the first family."""
    paths = [f"/pet{i}" for i in range(4)]
    folder = _record(tmp_path, paths, paths)

    # Taking opposite ends of two identical shuffles makes a matching index impossible.
    trials = [_draw(folder, seed, 1).trials[0] for seed in range(16)]
    assert any(trial.tests == [f"pets.{paths.index(trial.family.operation.split()[1])}"] for trial in trials)
    assert _draw(folder, 8, 1).trials == [trials[8]]
    assert _draw(folder, 8, 1, 4).trials[0].family == trials[8].family


def test_operations_take_turns_inside_a_kind(tmp_path: Path) -> None:
    """Requirement: Every eligible operation gets a turn before a busy operation gets a second turn."""
    paths = ["/pets", "/orders", "/users"]
    folder = _record(tmp_path, paths, [f"/pets?command={i}" for i in range(20)] + paths[1:])
    plan = _draw(folder, 25, 100)
    assert {trial.family.operation for trial in plan.trials[:3]} == {f"GET {path}" for path in paths}
    assert len({trial.family for trial in plan.trials}) == 22
    assert _draw(folder, 25, 3).trials == plan.trials[:3]
    assert FaultPlan.build(Recording(folder), 100, 25, 1) == plan


def test_every_fault_plan_builder_takes_turns_by_operation(tmp_path: Path) -> None:
    from lesstests.faults.plan_fault_injection import FaultPlan as Planner

    assert FaultPlan is Planner
    paths = ["/pets", "/orders", "/users"]
    folder = _record(tmp_path, paths, [f"/pets?command={i}" for i in range(20)] + paths[1:])
    plan = FaultPlan.build(Recording(folder), 3, 25, 1)
    assert {trial.family.operation for trial in plan.trials} == {f"GET {path}" for path in paths}
    assert not any("build" in vars(base) for base in FaultPlan.__mro__[1:])
