from pathlib import Path
from types import TracebackType
from typing import Self

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.policies import AfterDifference, AfterUnsafe, AfterWrites, Once, ResetPolicies
from lesstests.record.proxy import Address, Proxy
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import EveryClass, EveryTest
from lesstests.record.recording_storage import Recording
from lesstests.record.test_recorder import Recorder
from lesstests.subject.java import JavaTest, JvmRunner, MavenProject, Outcome, RunResult

A, B, C, D = (JavaTest("s.Api", name) for name in "abcd")


def _exchange(method: str, status: int, target: str = "/v2/pet") -> Exchange:
    return Exchange(HttpRequest(method, target, Headers(), Body()), HttpResponse(status, "", Headers(), Body()))


def _resets(policy: AfterWrites | AfterUnsafe | Once, traffic: list[list[Exchange]]) -> list[bool]:
    """Feed each test's traffic after asking whether it gets a reset, as the recorder does."""
    due, previous = [], None
    for test, exchanges in zip((A, B, C, D), traffic, strict=False):
        due.append(policy.due(previous, test))
        policy.observe(exchanges, [])
        previous = test
    return due


def test_after_writes_resets_only_after_an_accepted_unsafe_request() -> None:
    traffic = [[_exchange("GET", 200), _exchange("POST", 400)], [_exchange("put", 201)], [_exchange("HEAD", 200)], []]
    assert _resets(AfterWrites(), traffic) == [True, False, True, False]


def test_after_unsafe_also_resets_after_a_rejected_unsafe_request() -> None:
    traffic = [[_exchange("GET", 200), _exchange("DELETE", 404)], [_exchange("OPTIONS", 200)], [], []]
    assert _resets(AfterUnsafe(), traffic) == [True, True, False, False]


def test_once_resets_before_the_first_test_only() -> None:
    once = Once()
    assert _resets(once, [[_exchange("POST", 200)], [_exchange("DELETE", 200)], [], []]) == [True, False, False, False]
    once.observe([], ["POST /v2/pet: connection reset"])
    assert once.due(D, A) is False


def test_a_request_without_an_answer_counts_as_a_change() -> None:
    policy = AfterWrites()
    assert policy.due(None, A) is True
    policy.observe([], ["GET /v2/pet: timed out"])
    assert policy.due(A, B) is True
    assert policy.due(B, C) is False


def test_the_new_policies_name_themselves_and_redo_everything_after_a_stop() -> None:
    assert AfterWrites().facts() == {"reset": "after writes"}
    assert AfterUnsafe().redo({A}, [A, B]) == {A}
    assert Once().redo({A, B}, [A, B]) == set()


def test_a_named_get_counts_as_a_write_for_both_traffic_policies(tmp_path: Path) -> None:
    writes = frozenset({ResetPolicies.write("get /reset?all=1")})
    assert writes == {"GET /reset"}
    traffic = [[_exchange("GET", 200, "/reset?all=1")], [_exchange("GET", 500, "/reset")], [_exchange("GET", 200)], []]
    assert _resets(AfterWrites(writes), traffic) == [True, True, False, False]
    assert _resets(AfterUnsafe(writes), traffic) == [True, True, True, False]
    assert _resets(AfterWrites(), traffic) == [True, False, False, False]
    policy = ResetPolicies.make("after-unsafe", Recording(tmp_path), writes)
    assert policy.facts() == {"reset": "after unsafe", "reset_writes": "GET /reset"}
    with pytest.raises(ValueError, match="method and a path"):
        ResetPolicies.write("/reset")


@pytest.mark.parametrize("text", ["GTE /reset", "POST /reset"])
def test_a_named_write_with_a_mistyped_or_already_counted_method_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="other methods already count"):
        ResetPolicies.write(text)


def test_the_registry_makes_a_fresh_policy_each_time(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    first = ResetPolicies.make("after-writes", recording)
    first.observe([_exchange("POST", 200)], [])
    assert first.due(A, B) is True
    assert ResetPolicies.make("after-writes", recording).due(A, B) is False
    assert isinstance(ResetPolicies.make("every-test", recording), EveryTest)
    assert isinstance(ResetPolicies.make("every-class", recording), EveryClass)
    with pytest.raises(KeyError, match="nightly"):
        ResetPolicies.make("nightly", recording)


def test_after_a_difference_reads_the_recorded_outcomes_and_asks_again_only_on_a_change(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.save(RecordedTest(A, Outcome.PASSED, 1.0))
    recording.save(RecordedTest(B, Outcome.FAILED, 1.0))
    policy = ResetPolicies.make("after-difference", recording)
    assert isinstance(policy, AfterDifference)
    assert policy.again(RecordedTest(A, Outcome.FAILED, 1.0)) is True
    assert policy.again(RecordedTest(B, Outcome.FAILED, 1.0)) is False
    assert policy.again(RecordedTest(C, Outcome.ERROR, 1.0)) is False
    policy.observe([_exchange("DELETE", 200)], ["lost"])
    assert policy.due(None, A) is True
    assert policy.due(A, B) is False
    assert policy.facts() == {"reset": "after a difference"}
    assert not AfterWrites().again(RecordedTest(A, Outcome.FAILED, 1.0))


class LogProxy(Proxy):
    """A proxy that never opens its port. The fake runner writes straight into its log."""

    def __init__(self) -> None:
        super().__init__(Address("127.0.0.1", 0))

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        pass


class FakeService:
    def __init__(self) -> None:
        self.calls: list[str] = []

    @property
    def address(self) -> Address:
        return Address("127.0.0.1", 1)

    def start(self) -> None:
        self.calls.append("start")

    def reset(self) -> None:
        self.calls.append("reset")

    def stop(self) -> None:
        self.calls.append("stop")


class TrafficRunner(JvmRunner):
    """Puts the planned exchanges of each test in the proxy log in place of starting a JVM."""

    def __init__(self, tmp_path: Path, proxy: LogProxy, calls: list[str], plan: dict[str, list[Exchange]]) -> None:
        super().__init__(MavenProject(tmp_path, tmp_path), tmp_path)
        self._proxy = proxy
        self._calls = calls
        self._plan = plan

    def run(self, test: JavaTest) -> RunResult:
        self._calls.append(f"run {test.method}")
        for exchange in self._plan.get(test.method, []):
            self._proxy.log.add(exchange)
        return RunResult(Outcome.PASSED, 0.5)


class NoSuite:
    def tests(self) -> list[JavaTest]:
        raise AssertionError("the run names its tests")


def test_the_recorder_feeds_the_policy_and_times_each_reset(tmp_path: Path) -> None:
    proxy, service = LogProxy(), FakeService()
    plan = {"b": [_exchange("GET", 200)], "c": [_exchange("POST", 200)]}
    runner = TrafficRunner(tmp_path, proxy, service.calls, plan)
    recorder = Recorder(NoSuite(), runner, service, proxy, Recording(tmp_path / "run"), AfterWrites())
    recorder.run({}, tests=[A, C, B, D])

    assert service.calls == ["start", "reset", "run a", "run c", "reset", "run b", "run d", "stop"]
    assert [reset.before for reset in recorder.resets] == [A, B]
    assert all(reset.seconds >= 0 for reset in recorder.resets)
    assert Recording(tmp_path / "run").meta()["reset"] == "after writes"


def test_a_late_answer_seen_before_a_test_still_counts(tmp_path: Path) -> None:
    proxy = LogProxy()

    class LateService(FakeService):
        def reset(self) -> None:
            super().reset()

            # A DELETE of an earlier test answers only after the first reset.
            if self.calls.count("reset") == 1:
                proxy.log.add(_exchange("DELETE", 204))

    service = LateService()
    runner = TrafficRunner(tmp_path, proxy, service.calls, {})
    recorder = Recorder(NoSuite(), runner, service, proxy, Recording(tmp_path / "run"), AfterUnsafe())
    recorder.run({}, tests=[A, B, C])

    # The late DELETE is left out of A's record, but the policy still resets before B.
    assert service.calls == ["start", "reset", "run a", "reset", "run b", "run c", "stop"]
    assert Recording(tmp_path / "run").records()[0].exchanges == []


class FlakyRunner(TrafficRunner):
    """Fails the first run of `b` only, like a test that saw what an earlier test left behind."""

    def run(self, test: JavaTest) -> RunResult:
        result = super().run(test)
        if test == B and self._calls.count("run b") == 1:
            return RunResult(Outcome.FAILED, 0.5)
        return result


def test_a_test_with_another_outcome_gets_a_reset_and_a_second_run_that_replaces_its_record(tmp_path: Path) -> None:
    proxy, service = LogProxy(), FakeService()
    runner = FlakyRunner(tmp_path, proxy, service.calls, {"b": [_exchange("POST", 200)]})
    policy = AfterDifference({A: Outcome.PASSED, B: Outcome.PASSED, C: Outcome.PASSED})
    recorder = Recorder(NoSuite(), runner, service, proxy, Recording(tmp_path / "run"), policy)
    recorder.run({}, tests=[A, B, C])

    assert service.calls == ["start", "reset", "run a", "run b", "reset", "run b", "run c", "stop"]
    assert [reset.before for reset in recorder.resets] == [A, B]
    assert [(first.test, first.outcome) for first in recorder.repeats] == [(B, Outcome.FAILED)]
    assert {record.test: record.outcome for record in Recording(tmp_path / "run").records()}[B] is Outcome.PASSED
