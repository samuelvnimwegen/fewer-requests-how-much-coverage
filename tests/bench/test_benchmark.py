import contextlib
import json
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest
from fake_restcov import FakeRestCov

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.bench.benchmark import Benchmark, BenchReport, BenchRun
from lesstests.bench.versions import SuiteVersion, VersionPlan
from lesstests.coverage.code import BenchCode
from lesstests.coverage.jacoco import CodeCounts, CodeKept
from lesstests.coverage.restcov import CoverageSet
from lesstests.record.proxy import Address
from lesstests.subject.java import JavaTest, Outcome, SuiteRun

SPEC = {"openapi": "3.0.0", "paths": {"/files": {"get": {"parameters": [{"in": "query", "name": "corpora"}]}}}}


class FakeLog:
    def __init__(self) -> None:
        self.pending: list[Exchange] = []

    def take(self) -> tuple[list[Exchange], list[str]]:
        taken, self.pending = self.pending, []
        return taken, []


class FakeRunner:
    """Every test sends one request, and a run takes one second per test."""

    def __init__(self, log: FakeLog) -> None:
        self.log = log
        self.order: list[int] = []

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        self.order.append(len(tests))
        for test in tests:
            request = HttpRequest("GET", f"/files?corpora={test.method}", Headers(), Body())
            self.log.pending.append(Exchange(request, HttpResponse(200, "OK", Headers(), Body())))
        return SuiteRun(dict.fromkeys(tests, Outcome.PASSED), float(len(tests)))


class FakeService:
    def __init__(self) -> None:
        self.resets = 0

    @property
    def address(self) -> Address:
        return Address("127.0.0.1", 1)

    def start(self) -> None:
        pass

    def reset(self) -> None:
        self.resets += 1

    def stop(self) -> None:
        pass


def _plan() -> VersionPlan:
    def version(name: str, methods: str) -> SuiteVersion:
        return SuiteVersion(name, [JavaTest("g.Files", m) for m in methods], CoverageSet(), frozenset(), len(methods))

    return VersionPlan([version("Original", "abcd"), version("Select", "ab"), version("Select + Merge", "a")])


def _bench(tmp_path: Path) -> tuple[Benchmark, FakeRunner, FakeService]:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(SPEC))
    log = FakeLog()
    runner = FakeRunner(log)
    service = FakeService()
    measure = (FakeRestCov(), ApiDescription.load(spec))
    return Benchmark(_plan(), runner, contextlib.nullcontext(), log, service, measure), runner, service


def test_rounds_rotate_the_order_and_warm_up_runs_count_for_nothing(tmp_path: Path) -> None:
    benchmark, runner, service = _bench(tmp_path)
    runs = benchmark.run(tmp_path / "bench", rounds=3, warmup=1)
    assert runner.order == [4, 4, 2, 1, 2, 1, 4, 1, 4, 2]
    assert len(runs) == 9
    assert service.resets == 10
    assert {run.round for run in runs} == {1, 2, 3}


def test_a_stopped_benchmark_resumes_from_the_saved_runs(tmp_path: Path) -> None:
    benchmark, runner, _ = _bench(tmp_path)
    benchmark.run(tmp_path / "bench", rounds=2, warmup=0)
    runner.order.clear()
    benchmark.run(tmp_path / "bench", rounds=3, warmup=0)
    assert runner.order == [1, 4, 2]


def test_the_report_compares_every_round_with_its_own_original(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    runs = benchmark.run(tmp_path / "bench", rounds=6, warmup=0)
    report = BenchReport(_plan(), runs).markdown()
    assert "| Original | 4 | 4 | 4.0 s (4.0 to 4.0) |  | 4 | 100.0% of 4 | 100.0% of 4 |" in report
    assert "| Select | 2 | 2 | 2.0 s (2.0 to 2.0) | -50.0% | 2 | 50.0% of 4 | 50.0% of 4 |" in report
    assert "Select + Merge against Original: faster in 6 of 6 rounds, median change -75.0%" in report
    assert "Select + Merge against Select: faster in 6 of 6 rounds, median change -50.0%" in report


class FlakyRunner(FakeRunner):
    """The first run of the full suite dies before any test, like a JVM that loses its token request."""

    def __init__(self, log: FakeLog) -> None:
        super().__init__(log)
        self.failed = False

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        if len(tests) == 4 and not self.failed:
            self.failed = True
            self.order.append(0)
            return SuiteRun(dict.fromkeys(tests, Outcome.ERROR), 40.0)
        return super().run_suite(tests, name)


def test_a_run_whose_suite_never_started_is_repeated_and_counted(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    flaky = FlakyRunner(FakeLog())
    benchmark._runner = flaky
    benchmark._log = flaky.log
    runs = benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    assert flaky.order == [0, 4, 2, 1]
    assert all(run.started for run in runs)
    assert Benchmark.repeated(tmp_path / "bench") == 1
    assert "1 runs were repeated" in BenchReport(_plan(), runs, 1).markdown()


def test_the_report_refuses_a_run_that_never_started(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    runs = benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    runs[0].requests = 0
    runs[0].outcomes = {"error": 4}
    with pytest.raises(ValueError, match="never started: round 1 Original"):
        BenchReport(_plan(), runs)


def test_a_folder_with_runs_of_another_plan_is_refused(tmp_path: Path) -> None:
    benchmark, runner, _ = _bench(tmp_path)
    benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    other = VersionPlan([SuiteVersion("Original", [JavaTest("g.Files", "z")], CoverageSet(), frozenset(), 1)])
    log = FakeLog()
    measure = (FakeRestCov(), ApiDescription.load(tmp_path / "spec.json"))
    stale = Benchmark(other, FakeRunner(log), contextlib.nullcontext(), log, FakeService(), measure)
    with pytest.raises(ValueError, match="holds runs of another plan"):
        stale.run(tmp_path / "bench", rounds=1, warmup=0)


def test_a_plan_without_select_merge_only_compares_select_with_the_original(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    two = VersionPlan(_plan().versions[:2])
    benchmark._plan = two
    runs = benchmark.run(tmp_path / "bench", rounds=5, warmup=0)
    report = BenchReport(two, runs).markdown()
    assert "Select against Original: faster in 5 of 5 rounds" in report
    assert "Select + Merge" not in report


class TimeoutRunner(FakeRunner):
    """The full suite sends its requests but hits the suite timeout the first time."""

    def __init__(self, log: FakeLog) -> None:
        super().__init__(log)
        self.timed_out = False

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        run = super().run_suite(tests, name)
        if len(tests) == 4 and not self.timed_out:
            self.timed_out = True
            return SuiteRun(dict.fromkeys(tests, Outcome.ERROR), 7200.0, finished=False)
        return run


def test_a_run_that_hit_the_suite_timeout_is_repeated_instead_of_counted(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    slow = TimeoutRunner(FakeLog())
    benchmark._runner = slow
    benchmark._log = slow.log
    runs = benchmark.run(tmp_path / "bench", rounds=1, warmup=0)

    # It sent 4 requests, which used to make it look like a run that started.
    assert all(run.started and run.finished for run in runs)
    assert Benchmark.repeated(tmp_path / "bench") == 1
    failed = json.loads(next((tmp_path / "bench" / "runs" / "failed").glob("*.json")).read_text())
    assert (failed["requests"], failed["finished"]) == (4, False)


class AlwaysTimeoutRunner(FakeRunner):
    """Every run hits the suite timeout."""

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        return SuiteRun(dict.fromkeys(tests, Outcome.ERROR), 1.0, finished=False)


def test_a_saved_run_that_never_started_gets_another_go_on_resume(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    slow = AlwaysTimeoutRunner(FakeLog())
    benchmark._runner = slow
    benchmark._log = slow.log
    first = benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    assert not any(run.started for run in first)

    working = FakeRunner(FakeLog())
    benchmark._runner = working
    benchmark._log = working.log
    runs = benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    assert all(run.started for run in runs)
    assert sorted(working.order) == [1, 2, 4]


class FakeCode:
    def __init__(self, on: bool = True) -> None:
        self.calls: list[str] = []
        self._on = on

    @property
    def on(self) -> bool:
        return self._on

    def clear(self) -> None:
        self.calls.append("clear")

    def dump(self, path: Path) -> None:
        self.calls.append(f"dump {path.name}")

    needs_idle = True

    def idle(self, path: Path) -> None:
        self.calls.append("idle")

    def classes(self, target: Path) -> None:
        pass

    def facts(self) -> dict[str, bool]:
        return {"code_coverage": self._on}


class LoggingRunner(FakeRunner):
    def __init__(self, log: FakeLog, calls: list[str]) -> None:
        super().__init__(log)
        self.calls = calls

    def run_suite(self, tests: list[JavaTest], name: str) -> SuiteRun:
        self.calls.append(f"run {name}")
        return super().run_suite(tests, name)


def _bench_with(tmp_path: Path, code: FakeCode) -> Benchmark:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(SPEC))
    log = FakeLog()
    measure = (FakeRestCov(), ApiDescription.load(spec))
    runner = LoggingRunner(log, code.calls)
    return Benchmark(_plan(), runner, contextlib.nullcontext(), log, FakeService(), measure, code)


def test_every_run_starts_its_code_counters_from_zero_and_dumps_them(tmp_path: Path) -> None:
    code = FakeCode()
    _bench_with(tmp_path, code).run(tmp_path / "bench", rounds=1, warmup=1)
    assert code.calls == [
        "clear",
        "run testng/warmup-1",
        "dump warmup-1.exec",
        "clear",
        "run testng/round-1-original",
        "dump round-1-original.exec",
        "clear",
        "run testng/round-1-select",
        "dump round-1-select.exec",
        "clear",
        "run testng/round-1-select-merge",
        "dump round-1-select-merge.exec",
    ]


@pytest.mark.parametrize(("first", "second"), [(True, False), (False, True)])
def test_a_bench_folder_never_mixes_runs_with_and_without_the_agent(tmp_path: Path, first: bool, second: bool) -> None:
    _bench_with(tmp_path, FakeCode(first)).run(tmp_path / "bench", rounds=1, warmup=0)
    with pytest.raises(ValueError, match="JaCoCo agent"):
        _bench_with(tmp_path, FakeCode(second)).run(tmp_path / "bench", rounds=2, warmup=0)


def test_a_bench_folder_from_before_code_coverage_resumes_without_the_agent(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    (tmp_path / "bench" / "runs" / "agent.json").unlink()
    benchmark.run(tmp_path / "bench", rounds=2, warmup=0)
    with pytest.raises(ValueError, match="without the JaCoCo agent"):
        _bench_with(tmp_path, FakeCode()).run(tmp_path / "bench", rounds=2, warmup=0)


def test_the_report_adds_the_code_each_version_kept_of_its_rounds_original(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    runs = benchmark.run(tmp_path / "bench", rounds=2, warmup=0)
    full = CodeCounts(100, 40, 20)

    def kept(lines: int) -> CodeKept:
        return CodeKept(CodeCounts(lines, 10, 5), full)

    code = BenchCode(
        {
            **{("Original", number): CodeKept(full, full) for number in (1, 2)},
            ("Select", 1): kept(80),
            ("Select", 2): kept(90),
            **{("Select + Merge", number): kept(50) for number in (1, 2)},
        },
        {
            1: CodeKept(CodeCounts(90, 40, 20), CodeCounts(100, 40, 20)),
            2: CodeKept(CodeCounts(99, 40, 20), CodeCounts(100, 40, 20)),
            3: CodeKept(CodeCounts(95, 40, 20), CodeCounts(100, 40, 20)),
        },
    )
    report = BenchReport(_plan(), runs, 0, code).markdown()
    assert "| Lines kept | Branches kept | Methods kept |" in report
    select = next(line for line in report.splitlines() if line.startswith("| Select |"))
    assert select.endswith("| 85.0% of 100 | 25.0% of 40 | 25.0% of 20 |")
    assert "the Original runs reached a median of 95.0% of the 100 lines, 100.0% of the 40 branches" in report


def test_the_dumps_of_counted_runs_must_all_be_there(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    runs = benchmark.run(tmp_path / "bench", rounds=1, warmup=0)
    with pytest.raises(FileNotFoundError, match="round-1-original.exec"):
        Benchmark.dumps(tmp_path / "bench", runs)


def test_a_finished_benchmark_replays_progress_without_starting_anything(tmp_path: Path) -> None:
    benchmark, runner, service = _bench(tmp_path)
    expected = benchmark.run(tmp_path, rounds=2)
    runner.order.clear()
    proxy = MagicMock()
    benchmark._proxy = proxy
    benchmark._service = Mock(wraps=service)
    progress: list[BenchRun] = []
    actual = benchmark.run(tmp_path, rounds=2, warmup=2, progress=progress.append)
    assert actual == progress == expected
    assert BenchReport(_plan(), actual).markdown() == BenchReport(_plan(), expected).markdown()
    assert not proxy.mock_calls
    assert not benchmark._service.mock_calls
    assert not runner.order
    with pytest.raises(FileNotFoundError, match="round-1-original.exec"):
        Benchmark.dumps(tmp_path, actual)


@pytest.mark.parametrize("reason", ["missing", "timeout", "never started"])
def test_a_gap_still_warms_up_and_only_repeats_that_run(tmp_path: Path, reason: str) -> None:
    benchmark, runner, service = _bench(tmp_path)
    expected = benchmark.run(tmp_path, rounds=2)
    path = tmp_path / "runs" / "round-2-select-merge.json"
    if reason == "missing":
        path.unlink()
    else:
        saved = json.loads(path.read_text())
        if reason == "timeout":
            saved["finished"] = False
        else:
            saved.update(requests=0, outcomes={"error": 1})
        path.write_text(json.dumps(saved))
    runner.order.clear()
    service.resets = 0
    progress: list[BenchRun] = []
    assert benchmark.run(tmp_path, rounds=2, warmup=2, progress=progress.append) == expected
    assert progress == expected
    assert runner.order == [4, 4, 1]
    assert service.resets == 3
    assert BenchRun.from_dict(json.loads(path.read_text())) == expected[4]


def test_an_invalid_saved_run_is_reported_before_startup(tmp_path: Path) -> None:
    benchmark, _, service = _bench(tmp_path)
    benchmark.run(tmp_path, rounds=1)
    (tmp_path / "runs" / "round-1-select.json").write_text("{")
    benchmark._service = Mock(wraps=service)
    with pytest.raises(json.JSONDecodeError):
        benchmark.run(tmp_path, rounds=1)
    assert not benchmark._service.mock_calls


def test_a_failed_warmup_stops_the_service(tmp_path: Path) -> None:
    benchmark, _, service = _bench(tmp_path)
    benchmark._service = Mock(wraps=service)
    benchmark._runner = Mock()
    benchmark._runner.run_suite.side_effect = RuntimeError("warmup failed")
    with pytest.raises(RuntimeError, match="warmup failed"):
        benchmark.run(tmp_path, rounds=1)
    benchmark._service.stop.assert_called_once()


def test_resuming_preserves_submillisecond_differences_in_paired_runs(tmp_path: Path) -> None:
    benchmark, runner, _ = _bench(tmp_path)

    def measured(tests: list[JavaTest], name: str) -> SuiteRun:
        result = runner.run_suite(tests, name)
        return SuiteRun(result.outcomes, 1.0 + len(tests) / 10000)

    benchmark._runner = Mock()
    benchmark._runner.run_suite.side_effect = measured
    first = benchmark.run(tmp_path, rounds=5, warmup=0)
    resumed = benchmark.run(tmp_path, rounds=5, warmup=0)
    report = BenchReport(_plan(), first).markdown()
    assert "Select against Original: faster in 5 of 5 rounds" in report
    assert BenchReport(_plan(), resumed).markdown() == report
    assert resumed == first


def test_retries_after_resume_keep_every_failed_attempt_and_report(tmp_path: Path) -> None:
    benchmark, runner, _ = _bench(tmp_path)
    failures = iter(range(1, 5))

    def timed(tests: list[JavaTest], name: str) -> SuiteRun:
        if len(tests) == 4 and (attempt := next(failures, None)):
            reports = tmp_path / name
            reports.mkdir(parents=True, exist_ok=True)
            (reports / "console.log").write_text(str(attempt))
            return SuiteRun(dict.fromkeys(tests, Outcome.ERROR), float(attempt), finished=False)
        return runner.run_suite(tests, name)

    benchmark._runner = Mock()
    benchmark._runner.run_suite.side_effect = timed
    assert not benchmark.run(tmp_path, 1, warmup=0)[0].started
    assert all(run.started for run in benchmark.run(tmp_path, 1, warmup=0))
    assert Benchmark.repeated(tmp_path) == 4
    for attempt in range(1, 5):
        failed = tmp_path / "runs" / "failed" / f"round-1-original-attempt-{attempt}.json"
        assert json.loads(failed.read_text())["seconds"] == attempt
        report = tmp_path / "testng" / f"round-1-original-failed-{attempt}" / "console.log"
        assert report.read_text() == str(attempt)


def test_shorter_benchmark_counts_only_its_rounds_and_retains_later_evidence(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    benchmark.run(tmp_path, 2, warmup=0)
    failed = tmp_path / "runs" / "failed"
    failed.mkdir()
    for number in (1, 2, 10):
        (failed / f"round-{number}-original-attempt-1.json").write_text("{}")
    saved = tmp_path / "runs" / "round-2-original.json"
    previous = saved.read_bytes()
    benchmark.run(tmp_path, 1, warmup=0)
    assert Benchmark.repeated(tmp_path, 1) == 1
    assert Benchmark.repeated(tmp_path, 2) == 2
    assert Benchmark.repeated(tmp_path) == 3
    assert saved.read_bytes() == previous


def test_broken_extension_leaves_no_current_benchmark_report(tmp_path: Path) -> None:
    benchmark, _, _ = _bench(tmp_path)
    benchmark.run(tmp_path, 1, warmup=0)
    report = tmp_path / "report.md"
    report.write_text("# Benchmark\n")
    benchmark._runner = Mock()
    benchmark._runner.run_suite.side_effect = RuntimeError("stopped")
    with pytest.raises(RuntimeError, match="stopped"):
        benchmark.run(tmp_path, 2, warmup=0)
    assert not report.exists()
    assert (tmp_path / "runs/round-1-original.json").is_file()
