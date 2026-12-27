import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fake_restcov import FakeRestCov

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.jacoco import NoServerCoverage
from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.merge.merge_and_plan import MergeRoundRunner, MergeStudy
from lesstests.merge.merger import GroupKey, MapPair, MergedTest, MergeOutcome, MergePlanner, Merger
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import EveryTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, MavenProject, Outcome, RunResult


def test_the_same_merge_id_cannot_reuse_a_different_request(tmp_path: Path) -> None:
    subject = Mock()
    subject.reset_policy = EveryTest()
    subject.redo_skipped = 0
    connection = subject.connect.return_value
    connection.code = NoServerCoverage()
    connection.proxy = Mock()
    connection.proxy.__enter__ = Mock()
    connection.proxy.__exit__ = Mock()
    request = HttpRequest("GET", "/pets?sort=asc", Headers(), Body())
    exchange = Exchange(request, HttpResponse(200, "OK", Headers(), Body()))
    connection.proxy.log.take.return_value = ([exchange], [])
    folder = tmp_path / "round-1"
    project = MavenProject(tmp_path / "source", folder / "project")
    source = project.workdir / "src/test/java/small/Api.java"
    source.parent.mkdir(parents=True)
    source.write_text('class Api { String sort = "asc"; }')
    runner = MergeRoundRunner(subject, {"package": "small"}, {}, None)
    test = JavaTest("small.Api", "lesstestsMerged1")
    key = GroupKey("GET /pets", 200, "", "")
    base = JavaTest("small.Api", "a")
    merge = MergedTest(test, key, base, [], [MapPair('"sort"', '"asc"')], [], 1)
    with patch("lesstests.merge.merge_and_plan.Runners.of") as launch:
        launch.return_value.run.return_value = RunResult(Outcome.PASSED, 1)
        assert runner._record(project, [merge], folder)[test].exchanges == [exchange]
        assert runner._record(project, [merge], folder)[test].exchanges == [exchange]
        launch.return_value.run.assert_called_once()
        source.write_text('class Api { String sort = "desc"; }')
        merge.query[0] = MapPair('"sort"', '"desc"')
        with pytest.raises(ValueError, match="new --out"):
            runner._record(project, [merge], folder)

        saved = Recording(folder / "recording")
        saved.write_meta({k: v for k, v in saved.meta().items() if k != "merge_sources"})
        with pytest.raises(ValueError, match="new --out"):
            runner._record(project, [merge], folder)
        (saved.folder / "meta.json").unlink()
        with pytest.raises(ValueError, match="new --out"):
            runner._record(project, [merge], folder)


def test_a_previous_round_cannot_supply_extra_tests_to_the_final_plan(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/pets": {"get": {}}}}))
    meta = {
        "project": str(tmp_path / "source"),
        "subject": "petstore",
        "suite": "single-agent",
        "package": "small",
        "spec": str(spec),
    }
    recording.write_meta(meta)
    base = JavaTest("small.Api", "a")
    recording.save(RecordedTest(base, Outcome.PASSED, 1))
    coverage = SuiteCoverage({base: CoverageSet()}, CoverageSet(), {})
    out = tmp_path / "merge"
    saved = Recording(out / "merged")
    saved.write_meta(meta)
    saved.save(RecordedTest(JavaTest("small.Api", "stale"), Outcome.PASSED, 1))
    new = JavaTest("small.Api", "current")
    merge = MergedTest(new, GroupKey("GET /pets", 200, "", ""), base, [], [], [], 1)
    outcome = MergeOutcome([merge], {new: RecordedTest(new, Outcome.PASSED, 1)}, [])
    with (
        patch.object(Merger, "run", return_value=outcome),
        patch.object(MergePlanner, "edited_files", return_value={}),
        patch.object(MergeRoundRunner, "project"),
        pytest.raises(ValueError, match="stale"),
    ):
        MergeStudy(recording, FakeRestCov(), coverage, {}, 1).run(out)
    assert not saved.has(new)
