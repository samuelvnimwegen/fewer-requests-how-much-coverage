from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from lesstests.bench.benchmark import Benchmark, BenchReport, BenchRun
from lesstests.bench.versions import SuiteVersion, VersionPlan
from lesstests.coverage.restcov import CoverageSet
from lesstests.subject.java import JavaTest


@pytest.mark.parametrize("outcomes", [{"error": 2}, {"passed": 1, "error": 1}])
def test_bench_retries_missing_verdicts_even_after_requests(tmp_path: Path, outcomes: dict[str, int]) -> None:
    tests = [JavaTest("Api", name) for name in ("a", "b")]
    plan = VersionPlan([SuiteVersion("Original", tests, CoverageSet(), frozenset(), 2)])
    broken = BenchRun("Original", 1, 1, 0.1, outcomes, 1, 0, CoverageSet(), frozenset())
    complete = BenchRun("Original", 1, 1, 1.0, {"passed": 1, "failed": 1}, 2, 0, CoverageSet(), frozenset())
    with pytest.raises(ValueError, match="round 1 Original"):
        BenchReport(plan, [broken])
    bench = Benchmark(plan, Mock(), MagicMock(), Mock(), Mock(), (Mock(), Mock()))
    with patch.object(bench, "_once", side_effect=[broken, complete]):
        assert bench.run(tmp_path, 1, warmup=0) == [complete]
        assert Benchmark.repeated(tmp_path) == 1
        assert bench.run(tmp_path, 1, warmup=0) == [complete]
