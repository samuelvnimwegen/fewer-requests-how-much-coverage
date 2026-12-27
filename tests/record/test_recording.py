import http.client
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.failures import Failure
from lesstests.record.proxy import Address, RecordingProxy
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import EveryClass, EveryTest
from lesstests.record.recording_storage import Recording
from lesstests.record.test_recorder import Recorder
from lesstests.subject.java import JavaSuite, JavaTest, JvmRunner, MavenProject, Outcome, RunResult

SUITE = """package suite;

public class Api {
    @Test public void a() {}
    @Test public void b() {}
    @Test public void c() {}
}
"""


def _record(method: str, outcome: Outcome, statuses: list[int]) -> RecordedTest:
    exchanges = [
        Exchange(
            HttpRequest("GET", f"/v2/pet/{number}", Headers((("Host", "localhost:8081"),)), Body()),
            HttpResponse(status, "", Headers((("Content-Type", "application/json"),)), Body(b"{}")),
        )
        for number, status in enumerate(statuses)
    ]
    return RecordedTest(JavaTest("suite.Pet", method), outcome, 1.25, exchanges)


def test_saved_records_come_back_with_their_logs(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    first, second = _record("b", Outcome.PASSED, [200, 404]), _record("a", Outcome.FAILED, [])
    recording.save(first)
    recording.save(second)
    assert recording.has(first.test)
    assert [record.test.method for record in recording.records()] == ["a", "b"]
    assert recording.records()[1].exchanges == first.exchanges
    assert sorted(path.name for path in recording.logs_of(first.test).iterdir()) == [
        "1-request.txt",
        "1-response.txt",
        "2-request.txt",
        "2-response.txt",
    ]
    assert list(recording.logs_of(second.test).iterdir()) == []


def test_saving_again_replaces_old_logs(tmp_path: Path) -> None:
    recording = Recording(tmp_path)
    recording.save(_record("a", Outcome.PASSED, [200, 200, 200]))
    recording.save(_record("a", Outcome.PASSED, [200]))
    assert len(list(recording.logs_of(JavaTest("suite.Pet", "a")).iterdir())) == 2


def test_gathered_logs_hold_one_folder_per_test(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    tests = [_record("a", Outcome.PASSED, [200]), _record("b", Outcome.PASSED, [201])]
    for record in tests:
        recording.save(record)
    target = recording.gather_logs([tests[1].test], tmp_path / "joined")
    assert [path.name for path in target.iterdir()] == ["suite.Pet.b"]


class OkHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def upstream() -> Iterator[Address]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), OkHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Address("127.0.0.1", server.server_address[1])
    server.shutdown()
    server.server_close()


class FakeService:
    """Logs its calls. A reset leaves a stale exchange behind, like a late answer from the test before."""

    def __init__(self, upstream: Address, proxy: RecordingProxy, start_error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self._upstream = upstream
        self._proxy = proxy
        self._start_error = start_error

    @property
    def address(self) -> Address:
        return self._upstream

    def start(self) -> None:
        self.calls.append("start")
        if self._start_error is not None:
            raise self._start_error

    def reset(self) -> None:
        self.calls.append("reset")
        stale = HttpRequest("GET", "/stale", Headers(), Body())
        self._proxy.log.add(Exchange(stale, HttpResponse(200, "OK", Headers(), Body())))

    def stop(self) -> None:
        self.calls.append("stop")


class FakeRunner(JvmRunner):
    """Sends one request through the proxy in place of starting a JVM."""

    def __init__(self, tmp_path: Path, proxy: RecordingProxy, calls: list[str]) -> None:
        super().__init__(MavenProject(tmp_path, tmp_path), tmp_path)
        self._proxy = proxy
        self._calls = calls

    def run(self, test: JavaTest) -> RunResult:
        self._calls.append(f"run {test.method}")
        connection = http.client.HTTPConnection("127.0.0.1", self._proxy.port, timeout=5)
        try:
            connection.request("GET", f"/{test.method}")
            connection.getresponse().read()
        finally:
            connection.close()
        return RunResult(Outcome.PASSED, 0.5)


def _suite(tmp_path: Path) -> JavaSuite:
    folder = tmp_path / "project" / "src" / "test" / "java" / "suite"
    folder.mkdir(parents=True)
    (folder / "Api.java").write_text(SUITE)
    return JavaSuite(tmp_path / "project", "suite")


def test_recorder_skips_recorded_tests_resets_before_each_and_stops_last(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    recording.save(RecordedTest(JavaTest("suite.Api", "b"), Outcome.FAILED, 1.0))
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = FakeRunner(tmp_path, proxy, service.calls)
    Recorder(_suite(tmp_path), runner, service, proxy, recording).run({"suite": "x"})

    assert service.calls == ["start", "reset", "run a", "reset", "run c", "stop"]
    records = {record.test.method: record for record in recording.records()}
    assert [exchange.request.target for exchange in records["a"].exchanges] == ["/a"]
    assert [exchange.request.target for exchange in records["c"].exchanges] == ["/c"]
    assert records["b"].outcome is Outcome.FAILED
    assert recording.meta()["tests"] == 3
    assert "finished" in recording.meta()


def test_recorder_stops_the_service_when_its_start_fails(tmp_path: Path, upstream: Address) -> None:
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy, TimeoutError("never answered"))
    runner = FakeRunner(tmp_path, proxy, service.calls)
    recorder = Recorder(_suite(tmp_path), runner, service, proxy, Recording(tmp_path / "rec"))
    with pytest.raises(TimeoutError):
        recorder.run({})
    assert service.calls == ["start", "stop"]


def test_resume_with_other_facts_stops_before_anything_runs(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"suite": "single-agent", "started": "old"})
    before = (recording.folder / "meta.json").read_text()
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    recorder = Recorder(_suite(tmp_path), FakeRunner(tmp_path, proxy, service.calls), service, proxy, recording)
    with pytest.raises(ValueError, match="suite"):
        recorder.run({"suite": "multi-agent"})
    assert service.calls == []
    assert (recording.folder / "meta.json").read_text() == before


def test_resume_with_a_test_that_left_the_suite_stops(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    recording.save(RecordedTest(JavaTest("suite.Api", "gone"), Outcome.PASSED, 1.0))
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    recorder = Recorder(_suite(tmp_path), FakeRunner(tmp_path, proxy, service.calls), service, proxy, recording)
    with pytest.raises(ValueError, match="suite.Api.gone"):
        recorder.run({})
    assert service.calls == []


def test_resume_keeps_the_first_start_time(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"suite": "x", "started": "old"})
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    recorder = Recorder(_suite(tmp_path), FakeRunner(tmp_path, proxy, service.calls), service, proxy, recording)
    recorder.run({"suite": "x"})
    assert recording.meta()["started"] == "old"
    assert "finished" in recording.meta()


def test_a_resume_ignores_the_facts_every_run_writes_itself(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "round")
    recording.write_meta({"suite": "single-agent", "tests": 1, "started": "18:00", "finished": "18:01"})

    # A merge round gets the facts of the recording it came from, with that recording's own counts and times.
    recording.check_resume({"suite": "single-agent", "tests": 7, "started": "17:00", "finished": "17:30"}, [])
    with pytest.raises(ValueError, match="another suite"):
        recording.check_resume({"suite": "multi-agent", "tests": 1}, [])


class ListedSuite:
    def __init__(self, tests: list[JavaTest]) -> None:
        self._tests = tests

    def tests(self) -> list[JavaTest]:
        return sorted(self._tests)


def _two_classes() -> ListedSuite:
    return ListedSuite([JavaTest("s.A", "a1"), JavaTest("s.A", "a2"), JavaTest("s.B", "b1"), JavaTest("s.B", "b2")])


def test_a_per_class_reset_only_comes_before_the_first_test_of_each_class(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = FakeRunner(tmp_path, proxy, service.calls)
    Recorder(_two_classes(), runner, service, proxy, recording, EveryClass()).run({"suite": "x"})

    assert service.calls == ["start", "reset", "run a1", "run a2", "reset", "run b1", "run b2", "stop"]
    assert recording.meta()["reset"] == "every class"


def test_a_resume_records_a_half_done_class_again_from_its_first_test(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    recording.save(RecordedTest(JavaTest("s.A", "a1"), Outcome.PASSED, 1.0))
    recording.save(RecordedTest(JavaTest("s.B", "b1"), Outcome.FAILED, 1.0))
    recording.save(RecordedTest(JavaTest("s.B", "b2"), Outcome.FAILED, 1.0))
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = FakeRunner(tmp_path, proxy, service.calls)
    Recorder(_two_classes(), runner, service, proxy, recording, EveryClass()).run({})

    # Class A stopped after a1, so a2 alone would miss what a1 left behind. Class B was done and stays.
    assert service.calls == ["start", "reset", "run a1", "run a2", "stop"]
    assert {record.test.method: record.outcome for record in recording.records()}["b1"] is Outcome.FAILED


def test_the_default_reset_policy_adds_no_fact_so_older_recordings_still_resume(tmp_path: Path) -> None:
    assert EveryTest().facts() == {}
    assert EveryTest().redo({JavaTest("s.A", "a1")}, _two_classes().tests()) == set()
    assert EveryClass().due(JavaTest("s.A", "a1"), JavaTest("s.A", "a2")) is False
    assert EveryClass().due(None, JavaTest("s.A", "a2")) is True


def test_the_recorder_keeps_the_suites_order(tmp_path: Path, upstream: Address) -> None:
    class OrderedSuite:
        def tests(self) -> list[JavaTest]:
            return [JavaTest("s.B", "second"), JavaTest("s.B", "first"), JavaTest("s.A", "a1")]

    recording = Recording(tmp_path / "rec")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = FakeRunner(tmp_path, proxy, service.calls)
    Recorder(OrderedSuite(), runner, service, proxy, recording, EveryClass()).run({})

    # JUnit runs `second` before `first` here, for example through @Order, and the recording follows it.
    assert service.calls == ["start", "reset", "run second", "run first", "reset", "run a1", "stop"]


class FakeCode:
    """Logs the code coverage calls next to the service's, and writes each dump as a file."""

    def __init__(self, calls: list[str], recording: Recording | None = None) -> None:
        self.calls = calls
        self.recording = recording

    @property
    def on(self) -> bool:
        return True

    def clear(self) -> None:
        self.calls.append("clear")

    def dump(self, path: Path) -> None:
        self.calls.append(f"dump {path.name}")

        # A record saved before its dump would look finished to a resume that never got the dump.
        if self.recording is not None:
            assert not (self.recording.tests_folder / f"{path.stem}.json").exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("dump")

    needs_idle = True

    def idle(self, path: Path) -> None:
        self.calls.append("idle")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("idle")

    def classes(self, target: Path) -> None:
        self.calls.append("classes")

    def facts(self) -> dict[str, bool]:
        return {"code_coverage": True}


def test_the_code_counters_start_from_zero_after_every_reset_and_dump_after_every_test(
    tmp_path: Path, upstream: Address
) -> None:
    recording = Recording(tmp_path / "rec")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = FakeRunner(tmp_path, proxy, service.calls)
    code = FakeCode(service.calls, recording)
    Recorder(_suite(tmp_path), runner, service, proxy, recording, EveryClass(), code).run({})

    # One class, so one reset. The dump of a test comes before the next test runs.
    assert service.calls == [
        "start",
        "idle",
        "reset",
        "clear",
        "run a",
        "dump suite.Api.a.exec",
        "run b",
        "dump suite.Api.b.exec",
        "run c",
        "dump suite.Api.c.exec",
        "stop",
    ]
    assert recording.exec_of(JavaTest("suite.Api", "b")).read_text() == "dump"
    assert recording.meta()["code_coverage"] is True


def test_a_resumed_recording_keeps_its_first_idle_dump(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    recording.idle_file.parent.mkdir(parents=True)
    recording.idle_file.write_text("first")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = FakeRunner(tmp_path, proxy, service.calls)
    Recorder(_suite(tmp_path), runner, service, proxy, recording, code=FakeCode(service.calls)).run({})
    assert "idle" not in service.calls
    assert recording.idle_file.read_text() == "first"


@pytest.mark.parametrize(("stored", "new"), [({}, {"code_coverage": True}), ({"code_coverage": True}, {})])
def test_a_recording_with_code_coverage_and_one_without_never_mix(
    tmp_path: Path, stored: dict[str, bool], new: dict[str, bool]
) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"suite": "x", **stored})
    with pytest.raises(ValueError, match="code_coverage"):
        recording.check_resume({"suite": "x", **new}, [])


def test_a_recording_from_before_code_coverage_still_resumes_without_it(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"suite": "x"})
    recording.check_resume({"suite": "x"}, [])
    assert not recording.has_code_coverage


def test_a_recording_reads_the_failure_of_each_red_test_from_its_report(tmp_path: Path) -> None:
    """Requirement: A passing test and a red test without a report have no failure."""
    recording = Recording(tmp_path)
    for method, outcome in (("red", Outcome.FAILED), ("lost", Outcome.ERROR), ("green", Outcome.PASSED)):
        recording.save(_record(method, outcome, [404]))
    for method in ("red", "green"):
        folder = tmp_path / "testng" / f"suite.Pet.{method}"
        folder.mkdir(parents=True)
        (folder / "testng-results.xml").write_text(
            f'<testng-results><class name="suite.Pet"><test-method name="{method}" status="FAIL">'
            '<exception class="java.lang.AssertionError"><message>expected [400] but found [404]</message>'
            "</exception></test-method></class></testng-results>",
            encoding="utf-8",
        )
    assert recording.failures() == {
        JavaTest("suite.Pet", "red"): Failure("java.lang.AssertionError", "expected [400] but found [404]")
    }


class SkippingRunner(FakeRunner):
    """Comes back skipped for the first `skips` runs of test `a`, like a setup that fails by chance."""

    def __init__(self, tmp_path: Path, proxy: RecordingProxy, calls: list[str], skips: int) -> None:
        super().__init__(tmp_path, proxy, calls)
        self.skips = skips

    def run(self, test: JavaTest) -> RunResult:
        result = super().run(test)
        if test.method == "a" and self.skips:
            self.skips -= 1
            return RunResult(Outcome.SKIPPED, 0.5)
        return result


def test_a_skipped_test_is_reset_and_run_again_until_it_runs(
    tmp_path: Path, upstream: Address, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = Recording(tmp_path / "rec")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = SkippingRunner(tmp_path, proxy, service.calls, skips=2)
    Recorder(_suite(tmp_path), runner, service, proxy, recording, redo_skipped=3).run({"suite": "x"})

    assert service.calls[:7] == ["start", "reset", "run a", "reset", "run a", "reset", "run a"]
    record = {record.test.method: record for record in recording.records()}["a"]
    assert record.outcome is Outcome.PASSED

    # Only the last run's requests count, and each redo says so.
    assert [exchange.request.target for exchange in record.exchanges] == ["/a"]
    out = capsys.readouterr().out
    assert "Redo 1 of 3: suite.Api.a was skipped" in out
    assert "Redo 2 of 3: suite.Api.a was skipped" in out
    assert "Redo 3" not in out
    assert recording.meta()["redo_skipped"] == 3
    assert recording.skipped() == []


def test_redo_gives_up_after_its_limit_and_keeps_the_skip(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = SkippingRunner(tmp_path, proxy, service.calls, skips=10)
    Recorder(_suite(tmp_path), runner, service, proxy, recording, redo_skipped=2).run({})
    assert service.calls.count("run a") == 3
    assert recording.skipped() == [JavaTest("suite.Api", "a")]


def test_without_redo_a_skipped_test_runs_once(tmp_path: Path, upstream: Address) -> None:
    recording = Recording(tmp_path / "rec")
    proxy = RecordingProxy(Address("127.0.0.1", 0), upstream)
    service = FakeService(upstream, proxy)
    runner = SkippingRunner(tmp_path, proxy, service.calls, skips=1)
    Recorder(_suite(tmp_path), runner, service, proxy, recording).run({})
    assert service.calls.count("run a") == 1
    assert recording.skipped() == [JavaTest("suite.Api", "a")]
    assert "redo_skipped" not in recording.meta()


def test_a_resume_with_another_redo_count_goes_on(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"suite": "single-agent", "redo_skipped": 3})
    recording.check_resume({"suite": "single-agent"}, [])
