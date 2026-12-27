from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fake_boundary import GET_ORDER, FakeSession, make_recording

from lesstests.api_traffic.request_response import Exchange
from lesstests.boundary.runs import BoundarySession, PlanRun, PlanRuns, RunStore
from lesstests.subject.java import Outcome, RunResult
from lesstests.wire.plan import Change, Edit, Place, WirePlan
from lesstests.wire.session import WireSession

ORDER_ONE = WirePlan((Edit(0, "GET /store/order/{orderId}", Change(Place("path", ("orderId",)), 1)),), True)


def test_a_stored_run_survives_json(tmp_path: Path) -> None:
    run = FakeSession(make_recording(tmp_path / "rec")).run(GET_ORDER, ORDER_ONE, 2)
    run.console = "AssertionError"
    store = RunStore(tmp_path / "store")
    assert store.load(GET_ORDER, ORDER_ONE, 2) is None
    store.save(run)
    assert store.path(GET_ORDER, ORDER_ONE, 2) == tmp_path / "store" / GET_ORDER / f"{ORDER_ONE.key}-2.json"
    assert store.load(GET_ORDER, ORDER_ONE, 2) == run
    assert store.load(GET_ORDER, ORDER_ONE, 1) is None

    # The test read its own 5. The log keeps the 1 the service really answered.
    upstream = run.upstream(0)
    assert upstream is not None and b'"id": 1' in upstream.body.data
    assert b'"id": 5' in run.exchanges[0].response.body.data
    assert run.upstream(3) is None and run.statuses == [200] and run.applied


def test_a_run_is_made_once_and_a_stored_run_starts_no_service(tmp_path: Path) -> None:
    session = FakeSession(make_recording(tmp_path / "rec"))
    with PlanRuns(RunStore(tmp_path / "store"), session.open) as runs:
        first = runs.get(GET_ORDER, ORDER_ONE)
        assert runs.get(GET_ORDER, ORDER_ONE) == first and runs.get(GET_ORDER, ORDER_ONE, 1).index == 1
        assert runs.made == 2 and session.opened == 1 and len(session.ran) == 2
    again = FakeSession(make_recording(tmp_path / "other"))
    with PlanRuns(RunStore(tmp_path / "store"), again.open) as runs:
        assert runs.get(GET_ORDER, ORDER_ONE) == first
        assert runs.made == 0 and again.opened == 0


def test_a_session_resets_arms_the_plan_and_takes_the_traffic_of_one_test(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    record = next(record for record in recording.records() if record.test.id == GET_ORDER)
    order: list[str] = []

    class Service:
        def reset(self) -> None:
            order.append("reset")

    class Log:
        def take(self) -> tuple[list[Exchange], list[str]]:
            order.append("take")
            return list(record.exchanges), []

    class Proxy:
        log = Log()

        def wire(self, session: WireSession | None) -> None:
            order.append("armed" if session is not None else "cleared")

    class Connection:
        service = Service()
        proxy = Proxy()

    class Runner:
        def run(self, test: Any) -> RunResult:
            order.append(f"run {test.id}")
            (tmp_path / "reports" / test.id).mkdir(parents=True)
            (tmp_path / "reports" / test.id / "console.log").write_text("x" * 5000 + "expected 5 but was 1")
            return RunResult(Outcome.FAILED, 1.5, 1)

    api = FakeSession(recording).api
    session = BoundarySession(Connection(), Runner(), api, tmp_path / "reports")  # type: ignore[arg-type]
    run = session.run(GET_ORDER, WirePlan(), 0)
    assert order == ["reset", "take", "armed", f"run {GET_ORDER}", "cleared", "take"]
    assert (run.outcome, run.seconds, run.statuses) == (Outcome.FAILED, 1.5, [200])
    assert run.wall > 0 and run.wire["requests"] == 0
    assert len(run.console) == 3000 and run.console.endswith("expected 5 but was 1")

    # A plan that failed stays armed for no later test.
    order.clear()
    Runner.run = lambda self, test: (_ for _ in ()).throw(RuntimeError("JVM failed"))  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="JVM failed"):
        session.run(GET_ORDER, WirePlan(), 0)
    assert order[-1] == "cleared"


def test_a_session_refuses_a_recording_that_did_not_reset_before_every_test(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    recording.write_meta({**recording.meta(), "reset": "every class"})
    subject = MagicMock()
    with (
        patch.dict("lesstests.boundary.runs.SUBJECTS", {"petstore": subject}),
        patch("lesstests.boundary.runs.Runners"),
        pytest.raises(ValueError, match="reset before every test, this one reset every class"),
        BoundarySession.open(recording, tmp_path / "out", {}),
    ):
        pass
    subject.connect.assert_not_called()


def test_a_plan_run_is_typed() -> None:
    run = PlanRun("suite.Pet.test", WirePlan(), 0, Outcome.PASSED, 1.0, 2.0)
    assert PlanRun.from_dict(run.to_dict()) == run
    assert run.applied and run.upstream(0) is None


def test_a_store_checks_the_recording_before_reusing_results(tmp_path: Path) -> None:
    recording = make_recording(tmp_path / "rec")
    store = RunStore.for_recording(tmp_path / "store", recording)
    assert not store.folder.exists()
    store.save(FakeSession(recording).run(GET_ORDER, ORDER_ONE, 0))
    assert RunStore.for_recording(store.folder, recording).load(GET_ORDER, ORDER_ONE, 0)
    Path(recording.meta()["spec"]).write_text("{}")
    with pytest.raises(ValueError, match="different recording"):
        RunStore.for_recording(store.folder, recording)


def test_a_run_with_a_proxy_error_can_be_retried(tmp_path: Path) -> None:
    session = FakeSession(make_recording(tmp_path / "rec"))
    run = session.run(GET_ORDER, ORDER_ONE, 0)
    run.errors = ["connection closed"]
    store = RunStore(tmp_path / "store")
    store.save(run)
    assert store.load(GET_ORDER, ORDER_ONE, 0) is None


def test_a_jvm_error_is_not_a_test_result_to_reuse(tmp_path: Path) -> None:
    store = RunStore(tmp_path / "store")
    store.save(PlanRun(GET_ORDER, ORDER_ONE, 0, Outcome.ERROR, 1, 1))
    assert store.load(GET_ORDER, ORDER_ONE, 0) is None
