import json
from collections.abc import Iterable
from pathlib import Path

import pytest
from fake_restcov import FakeRestCov

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.merge.merge_and_plan import MergeFolder, MergeRoundRunner, MergeStudy
from lesstests.merge.merger import GroupKey, MergedTest, MergePlanner, Merger
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import BuiltProject, CompileError, JavaTest, MavenProject, Outcome
from lesstests.subject.subjects import PETSTORE


class BatchPlanner(MergePlanner):
    def __init__(self, size: int) -> None:
        self.size = size

    def first_round(self) -> list[MergedTest]:
        key = GroupKey("GET /files", 200, "", "")
        base = JavaTest("s.Api", "base")
        return [MergedTest(JavaTest("s.Api", f"m{i}"), key, base, [], [], [], 1) for i in range(self.size)]

    def edited_files(self, merged: Iterable[MergedTest]) -> dict[Path, str]:
        return {Path("Api.java"): " ".join(m.test.method for m in merged)}


class Compiler:
    def __init__(self, bad: set[int], pair: set[int]) -> None:
        self.bad = bad
        self.pair = pair
        self.calls = 0
        self.ran: list[JavaTest] = []

    def record(
        self,
        merged: list[MergedTest],
        edited: dict[Path, str],
        folder: Path,
        *,
        solo_folders: list[Path] | None = None,
    ) -> dict[JavaTest, RecordedTest]:
        self.calls += 1
        ids = {int(name[1:]) for name in edited[Path("Api.java")].split()}
        if self.bad & ids or (self.pair and self.pair <= ids):
            raise CompileError("broken")
        self.ran.extend(m.test for m in merged)
        exchange = Exchange(
            HttpRequest("GET", "/files", Headers(()), Body()), HttpResponse(200, "", Headers(()), Body())
        )
        return {m.test: RecordedTest(m.test, Outcome.PASSED, 1.0, [exchange]) for m in merged}


@pytest.mark.parametrize(
    ("bad", "pair", "calls"),
    [
        (set(), set(), 1),
        ({0}, set(), 11),
        ({0, 31}, set(), 19),
        ({0, 1}, set(), 11),
        (set(range(0, 32, 2)), set(), 40),
        (set(range(32)), set(), 38),
        (set(), {0, 31}, 3),
        (set(), {0, 1}, 11),
    ],
)
def test_retry_keeps_the_same_tests_as_individual_builds(
    tmp_path: Path, bad: set[int], pair: set[int], calls: int
) -> None:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/files": {"get": {}}}}))
    planner = BatchPlanner(32)
    previous = Compiler(bad, pair)
    candidates = planner.first_round()
    try:
        previous.record(candidates, planner.edited_files(candidates), tmp_path)
    except CompileError:
        for merge in candidates:
            try:
                previous.record([merge], planner.edited_files([merge]), tmp_path)
            except CompileError:
                continue

    runner = Compiler(bad, pair)
    outcome = Merger(planner, runner, ApiDescription.load(spec, None), 1).run(tmp_path)
    assert runner.calls == calls
    assert [m.test for m in outcome.accepted] == list(outcome.records) == runner.ran == previous.ran
    assert [attempt["reason"] for attempt in outcome.attempts] == [
        "didn't compile" if index in bad else None for index in range(len(candidates))
    ]
    if pair:
        # The old retry accepted both individually. The final build must still reject the combination.
        with pytest.raises(CompileError):
            runner.record(outcome.accepted, planner.edited_files(outcome.accepted), tmp_path)


def test_every_retry_includes_the_earlier_accepted_edits(tmp_path: Path) -> None:
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {}}))
    planner = BatchPlanner(6)
    earlier, *pending = planner.first_round()
    runner = Compiler(set(), {0, 4})
    merger = Merger(planner, runner, ApiDescription.load(spec, None))
    records, broken = merger._record(pending, [earlier], tmp_path / "round-2")
    assert broken == {pending[3].test}
    assert list(records) == [m.test for m in pending if m.test not in broken]


def test_batch_retries_have_private_projects_and_one_dump_each(tmp_path: Path) -> None:
    candidates = BatchPlanner(3).first_round()
    batch = tmp_path / "round-1-batch-1-3"
    solos = [tmp_path / f"round-1-alone-{i}" for i in range(1, 4)]

    class Runner(MergeRoundRunner):
        def project(self, edited: dict[Path, str], folder: Path) -> BuiltProject:
            built = MavenProject(tmp_path / "source", folder / "project")
            built.workdir.mkdir(parents=True)
            (built.workdir / "state").write_text("clean")
            return built

        def _record(self, built: BuiltProject, merged: list[MergedTest], folder: Path) -> dict[JavaTest, RecordedTest]:
            (candidate,) = merged
            assert built.workdir == folder / "project"
            state = built.workdir / "state"
            assert state.read_text() == "clean"
            state.write_text(candidate.test.id)
            dump = Recording(folder / "recording").exec_of(candidate.test)
            dump.parent.mkdir(parents=True)
            dump.write_text(candidate.test.id)
            return {candidate.test: RecordedTest(candidate.test, Outcome.PASSED, 1.0)}

    runner = Runner(PETSTORE, {"project": str(tmp_path / "source")}, {}, None)
    records = runner.record(candidates, {}, batch, solo_folders=solos)
    assert list(records) == [m.test for m in candidates]
    assert (batch / "project" / "state").read_text() == "clean"
    merged = Recording(tmp_path / "merged")
    for test, solo in zip(records, solos, strict=True):
        assert (solo / "project" / "state").read_text() == test.id
        MergeStudy._copy_dump(tmp_path, merged, test)
        assert merged.exec_of(test).read_text() == test.id


@pytest.mark.parametrize("missing", [None, "class", "truncated", "dependency", "classpath"])
def test_empty_merge_reuses_only_an_available_recorded_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str | None
) -> None:
    rec = Recording(tmp_path / "rec")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {}}))
    rec.write_meta(
        {
            "project": str(tmp_path / "source"),
            "subject": "petstore",
            "suite": "single-agent",
            "package": "s",
            "spec": str(spec),
        }
    )
    test = JavaTest("s.Api", "a")
    rec.save(RecordedTest(test, Outcome.PASSED, 1.0))
    compiled = rec.project_folder / "target/test-classes/s/Api.class"
    compiled.parent.mkdir(parents=True)
    jar = tmp_path / "library.jar"
    if missing != "class":
        compiled.write_bytes(b"" if missing == "truncated" else b"\xca\xfe\xba\xbe")
    if missing != "dependency":
        jar.write_bytes(b"dependency")
    if missing != "classpath":
        (rec.project_folder / "classpath.txt").write_text(str(jar))
    builds: list[Path] = []
    monkeypatch.setattr(MavenProject, "prepare", lambda self: builds.append(self.workdir))
    study = MergeStudy(rec, FakeRestCov(), SuiteCoverage({test: CoverageSet()}, CoverageSet(), {}), {}, 1)
    out = tmp_path / "merge"
    for _ in range(2):
        study.run(out)
        assert MergeFolder(out).project == (out / "project" if missing else rec.project_folder)
        assert len(MergeFolder(out).plan().versions) == 3
    assert builds == ([out / "project"] * 2 if missing else [])


def test_a_conflict_between_kept_edits_still_stops_the_final_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = Recording(tmp_path / "rec")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/files": {"get": {}}}}))
    rec.write_meta(
        {
            "project": str(tmp_path / "source"),
            "subject": "petstore",
            "suite": "single-agent",
            "package": "s",
            "spec": str(spec),
        }
    )
    compiler = Compiler({1}, {0, 3})
    planner = BatchPlanner(4)
    out = tmp_path / "merge"

    def final(self: MergeRoundRunner, edited: dict[Path, str], folder: Path) -> None:
        assert folder == out
        assert edited == {Path("Api.java"): "m0 m2 m3"}
        compiler.record([], edited, folder)

    monkeypatch.setattr(MergePlanner, "first_round", planner.first_round)
    monkeypatch.setattr(MergePlanner, "edited_files", planner.edited_files)
    monkeypatch.setattr(MergeRoundRunner, "record", compiler.record)
    monkeypatch.setattr(MergeRoundRunner, "project", final)
    with pytest.raises(CompileError, match="broken"):
        MergeStudy(rec, FakeRestCov(), SuiteCoverage({}, CoverageSet(), {}), {}, 1).run(out)
    assert not (out / "plan.json").exists()
