import json
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fake_jacoco import FakeJaCoCo
from fake_restcov import FakeRestCov

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage import restcov as restcov_module
from lesstests.coverage.code import RecordingCode
from lesstests.coverage.comparison import CoverageComparison
from lesstests.coverage.jacoco import ServerCode
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome

SPEC = {
    "openapi": "3.0.0",
    "paths": {
        f"/{path}": {"get": {"parameters": [{"name": "on", "in": "query", "schema": {"type": "boolean"}}]}}
        for path in ("pets", "orders")
    },
}


def _test(name: str) -> JavaTest:
    return JavaTest("suite.Api", name)


def _save(recording: Recording, name: str, outcome: Outcome, *targets: str) -> None:
    exchanges = [
        Exchange(HttpRequest("GET", target, Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()))
        for target in targets
    ]
    recording.save(RecordedTest(_test(name), outcome, 1, exchanges))


def _recording(folder: Path, lost: Outcome = Outcome.ERROR) -> Recording:
    """The lost test shares one request with a passing test and sends another that no test with a verdict sends."""
    recording = Recording(folder / "rec")
    _save(recording, "failed", Outcome.FAILED, "/pets")
    _save(recording, "lost", lost, "/pets?on=true", "/orders?on=false")
    _save(recording, "passed", Outcome.PASSED, "/pets?on=true", "/pets")
    _save(recording, "skipped", Outcome.SKIPPED)
    (folder / "spec.json").write_text(json.dumps(SPEC))
    recording.write_meta({"spec": str(folder / "spec.json"), "tests": 4, "started": "then", "finished": "later"})
    return recording


@pytest.fixture
def restcov(monkeypatch: pytest.MonkeyPatch) -> FakeRestCov:
    fake = FakeRestCov()
    monkeypatch.setattr(restcov_module, "RestCov", lambda script, spec, base_path=None: fake)
    return fake


def _run(recording: Recording, *command: str) -> None:
    cli.main([*(command or ("coverage",)), "--recording", str(recording.folder), "--restcov", "restcov.py"])


def _saved(recording: Recording) -> dict[str, Any]:
    return json.loads((recording.folder / "coverage" / CoverageComparison.FILE).read_text())


def test_a_test_without_a_verdict_adds_its_own_items_to_observed_only(
    tmp_path: Path, restcov: FakeRestCov, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = _recording(tmp_path)
    _run(recording)
    saved = _saved(recording)

    # Both tests send `/pets?on=true`, which counts once.
    assert saved["observed"] == {
        "tests": 4,
        "requests": 5,
        "items": 5,
        "criteria": saved["observed"]["criteria"] | {"path": 3, "parameter_value": 2},
    }
    assert (saved["eligible"]["tests"], saved["eligible"]["requests"], saved["eligible"]["items"]) == (3, 3, 3)
    assert saved["eligible"]["criteria"]["path"] == 2 and saved["eligible"]["criteria"]["parameter_value"] == 1
    assert saved["only_observed"] == [
        ["parameter_value", "GET /orders query:on=false"],
        ["path", "GET /orders?on=false HTTP/1.1"],
    ]
    assert saved["without_verdict"] == [{"test": "suite.Api.lost", "requests": 2}]
    assert saved["documented"]["parameter_value"] == 4
    assert saved["server_code"] is None
    printed = capsys.readouterr().out.splitlines()
    rows = {line[:16].strip(): line[16:].split() for line in printed}
    assert rows[""] == ["observed", "eligible", "documented"]
    assert rows["tests"] == ["4", "3"] and rows["requests"] == ["5", "3"]
    assert rows["path"] == ["3", "2", "0"] and rows["parameter_value"] == ["2", "1", "4"]
    assert rows["all items"][:2] == ["5", "3"]
    assert "Items that only tests without a verdict reached: 2" in printed


def test_the_eligible_files_do_not_know_the_lost_test(tmp_path: Path, restcov: FakeRestCov) -> None:
    recording = _recording(tmp_path)
    _run(recording)
    folder = recording.folder / "coverage"
    for name in ("coverage.json", "parameter-values.json"):
        assert set(json.loads((folder / name).read_text())["tests"]) == {
            "suite.Api.failed",
            "suite.Api.passed",
            "suite.Api.skipped",
        }
    assert "orders" not in (folder / "coverage.json").read_text()
    if sys.platform != "win32":
        assert stat.S_IMODE((folder / CoverageComparison.FILE).stat().st_mode) == 0o600


def test_without_errors_both_scopes_are_equal_and_restcov_runs_no_extra_time(
    tmp_path: Path, restcov: FakeRestCov, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = _recording(tmp_path, Outcome.PASSED)
    _run(recording)
    saved = _saved(recording)
    assert saved["observed"] == saved["eligible"]
    assert saved["only_observed"] == saved["without_verdict"] == []

    # Three tests with a request and the whole suite.
    assert len(restcov.measured) == 4
    assert "Items that only" not in capsys.readouterr().out


def test_an_error_without_traffic_counts_as_a_test_but_needs_no_measurement(
    tmp_path: Path, restcov: FakeRestCov
) -> None:
    recording = _recording(tmp_path)
    _save(recording, "lost", Outcome.ERROR)
    _run(recording)
    saved = _saved(recording)
    assert (saved["observed"]["tests"], saved["eligible"]["tests"]) == (4, 3)
    assert saved["observed"]["items"] == saved["eligible"]["items"]
    assert len(restcov.measured) == 3


def test_a_missing_description_leaves_parameter_values_out_of_both_scopes(tmp_path: Path, restcov: FakeRestCov) -> None:
    recording = _recording(tmp_path)
    (tmp_path / "spec.json").unlink()
    _run(recording)
    saved = _saved(recording)
    assert all("parameter_value" not in saved[scope]["criteria"] for scope in ("observed", "eligible"))
    assert saved["observed"]["items"] == 3


def test_the_comparison_does_not_change_the_selection(tmp_path: Path, restcov: FakeRestCov) -> None:
    results = []
    for name in ("measured", "plain"):
        recording = _recording(tmp_path / name)
        if name == "measured":
            _run(recording)
        _run(recording, "select", "--budgets", "50", "--draws", "1")
        results.append(json.loads((recording.folder / "selection" / "selection.json").read_text()))
    chosen = [[(v["version"], v["tests"], v["covered"]) for v in result["versions"]] for result in results]
    assert chosen[0] == chosen[1]
    assert "suite.Api.lost" not in json.dumps(chosen)


def test_an_interrupted_recording_is_refused_and_keeps_the_earlier_results(
    tmp_path: Path, restcov: FakeRestCov
) -> None:
    recording = _recording(tmp_path)
    _run(recording)
    folder = recording.folder / "coverage"
    before = {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}
    meta = recording.meta()
    del meta["finished"]
    recording.write_meta(meta)
    restcov.measured.clear()
    with pytest.raises(ValueError, match="Resume record"):
        _run(recording)
    assert not restcov.measured
    assert {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()} == before
    assert not list(folder.glob("previous-*"))


def test_a_resumed_test_moves_to_eligible_and_the_old_comparison_is_archived(
    tmp_path: Path, restcov: FakeRestCov
) -> None:
    recording = _recording(tmp_path)
    _run(recording)
    first = _saved(recording)
    _save(recording, "lost", Outcome.PASSED, "/orders?on=false")
    _run(recording)
    (archive,) = (recording.folder / "coverage").glob("previous-*")
    assert json.loads((archive / CoverageComparison.FILE).read_text()) == first
    assert (archive / "coverage.json").is_file()
    saved = _saved(recording)
    assert saved["observed"] == saved["eligible"]
    assert (saved["eligible"]["tests"], saved["eligible"]["requests"]) == (4, 4)


def test_another_command_that_measures_again_sets_an_outdated_comparison_aside(
    tmp_path: Path, restcov: FakeRestCov
) -> None:
    recording = _recording(tmp_path)
    _run(recording)
    _save(recording, "new", Outcome.PASSED, "/orders")
    _run(recording, "select", "--budgets", "50", "--draws", "1")
    folder = recording.folder / "coverage"
    assert not (folder / CoverageComparison.FILE).exists()
    (archive,) = folder.glob("previous-*")
    assert (archive / CoverageComparison.FILE).is_file()


class ScopedJaCoCo(FakeJaCoCo):
    """Writes the report JaCoCo would give for the lines in the dumps."""

    def report(self, files: list[Path], classes: list[Path], xml: Path) -> Any:
        self.calls.append("report")
        lines = len({line for path in files for line in path.read_text().split()})
        counters = "".join(
            f'<counter type="{kind}" missed="{100 - seen}" covered="{seen}"/>'
            for kind, seen in (("LINE", lines), ("BRANCH", 0), ("METHOD", 0))
        )
        object.__setattr__(self, "report_xml", f'<report><package name="a">{counters}</package></report>')
        return super().report(files, classes, xml)


def _code(tmp_path: Path, lost: Outcome = Outcome.ERROR) -> tuple[Recording, RecordingCode, ScopedJaCoCo]:
    recording = _recording(tmp_path, lost)
    recording.write_meta({**recording.meta(), "subject": "petstore", "code_coverage": True})
    (recording.classes_folder / "classes").mkdir(parents=True)
    dumps = {"failed": "line:1", "lost": "line:1 line:9", "passed": "line:1 line:2", "skipped": ""}
    for name, lines in dumps.items():
        recording.exec_of(_test(name)).parent.mkdir(parents=True, exist_ok=True)
        recording.exec_of(_test(name)).write_text(lines)
    jacoco = ScopedJaCoCo(tmp_path)
    return recording, RecordingCode([recording], jacoco, ServerCode("a", ("classes",), 8083)), jacoco


def test_code_coverage_is_counted_for_both_scopes_and_labelled(
    tmp_path: Path, restcov: FakeRestCov, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    recording, code, _ = _code(tmp_path)
    monkeypatch.setattr(cli.JaCoCoOption, "recording_code", classmethod(lambda cls, args, recording, check=True: code))
    _run(recording)
    server = _saved(recording)["server_code"]
    assert (server["observed"]["lines"], server["eligible"]["lines"]) == (3, 2)
    assert "startup" in server["scope"]
    printed = capsys.readouterr().out
    assert "Server code. JaCoCo counts of the subject's server classes" in printed
    assert "  observed: {'lines': 3" in printed and "  eligible: {'lines': 2" in printed


def test_equal_scopes_share_one_code_check_and_an_observed_check_is_reused(tmp_path: Path) -> None:
    _, code, jacoco = _code(tmp_path / "same", Outcome.PASSED)
    assert code.check_observed() == code.check()
    assert jacoco.calls.count("report") == 1
    _, code, jacoco = _code(tmp_path / "other")
    assert code.check_observed() == code.check_observed()
    assert jacoco.calls.count("report") == 1


def test_a_lost_test_without_a_dump_leaves_only_the_eligible_code_count(tmp_path: Path) -> None:
    recording, code, _ = _code(tmp_path)
    recording.exec_of(_test("lost")).unlink()
    assert code.check_observed() is None
    assert code.check().covered.lines == 2


def test_pytest_collects_nothing_from_the_source_folder() -> None:
    """The module `test_recorder.py` has the name of a test file."""
    root = Path(__file__).parents[2]
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "src"]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True)
    assert result.returncode == pytest.ExitCode.NO_TESTS_COLLECTED, result.stdout + result.stderr
    assert "no tests collected" in result.stdout
