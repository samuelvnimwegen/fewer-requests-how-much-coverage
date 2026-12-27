import json
from pathlib import Path
from typing import Any

import pytest

from lesstests.labels.known_bug_retention import KnownBugsReport, KnownBugsStudy, SavedSelection
from lesstests.labels.labels import LabelError, LabelFile
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome

OUTCOMES = {"a": Outcome.FAILED, "b": Outcome.FAILED, "c": Outcome.PASSED, "d": Outcome.FAILED, "e": Outcome.PASSED}


def _id(name: str) -> str:
    return f"suite.Api.{name}"


def _recording(folder: Path) -> Recording:
    recording = Recording(folder)
    for name, outcome in OUTCOMES.items():
        recording.save(RecordedTest(JavaTest("suite.Api", name), outcome, 1.0))
    return recording


def _labels(**extra: dict[str, Any]) -> LabelFile:
    def bug(as_made: str, joined: str) -> dict[str, Any]:
        return {"label": "Bug", "faults": {"as made": as_made, "joined": joined}}

    tests = {_id("a"): bug("F1", "F1"), _id("b"): bug("F2", "F1"), _id("c"): bug("F3", "F3"), **extra}
    tests[_id("d")] = {"label": "Wrong Input"}
    return LabelFile.from_dict({"fault_labels": ["Bug"], "groupings": ["as made", "joined"], "tests": tests})


def _version(name: str, draw: int, *tests: str, budget: float | str = 0.5) -> dict[str, Any]:
    return {"version": name, "budget": budget, "draw": draw, "kept": len(tests), "tests": [_id(test) for test in tests]}


def _selection(folder: Path, versions: list[dict[str, Any]]) -> SavedSelection:
    path = folder / "selection.json"
    path.write_text(json.dumps({"tests": 5, "draws": 2, "versions": versions}))
    return SavedSelection.load(path)


def test_the_study_scores_the_full_suite_selected_and_every_draw(tmp_path: Path) -> None:
    versions = [_version("selected", 0, "d", "e"), _version("random", 1, "a", "b"), _version("random", 2, "a", "c")]
    study = KnownBugsStudy(_recording(tmp_path / "rec"), _labels(), _selection(tmp_path, versions))
    result = study.run(tmp_path / "out")

    assert result == json.loads((tmp_path / "out" / "known-bugs.json").read_text())
    assert result["full"] == {
        "kept": 5,
        "faults": {"as made": 3, "joined": 2},
        "labelled": {"Bug": 3, "Wrong Input": 1},
        "unlabelled": 1,
    }
    assert [(v["version"], v["draw"], v["faults"]["as made"], v["faults"]["joined"]) for v in result["versions"]] == [
        ("selected", 0, 0, 0),
        ("random", 1, 2, 1),
        ("random", 2, 2, 2),
    ]
    selected, random = result["summary"]
    assert (selected["draws"], selected["faults"]["as made"]) == (1, {"mean": 0.0, "lowest": 0, "highest": 0})
    assert random["draws"] == 2
    assert random["faults"]["joined"] == {"mean": 1.5, "lowest": 1, "highest": 2}
    assert random["labelled"]["Bug"] == {"mean": 2.0, "lowest": 2, "highest": 2}
    assert random["unlabelled"] == {"mean": 0.0, "lowest": 0, "highest": 0}


def test_a_kept_test_keeps_its_fault_even_when_it_passed_and_the_result_names_it(tmp_path: Path) -> None:
    study = KnownBugsStudy(
        _recording(tmp_path / "rec"), _labels(), _selection(tmp_path, [_version("selected", 0, "c")])
    )
    result = study.run(tmp_path / "out")
    assert result["versions"][0]["faults"] == {"as made": 1, "joined": 1}
    assert result["passed_with_fault_label"] == [_id("c")]
    assert f"passed in the recording: 1.\n* `{_id('c')}`" in (tmp_path / "out" / "report.md").read_text()


def test_the_report_shows_one_row_per_version_and_a_spread_for_draws(tmp_path: Path) -> None:
    versions = [_version("selected", 0, "d", "e"), _version("random", 1, "a", "b"), _version("random", 2, "a", "c")]
    versions += [_version("selected", 0, "a", budget="cover"), _version("length-matched-random", 1, "a", budget=0.125)]
    study = KnownBugsStudy(_recording(tmp_path / "rec"), _labels(), _selection(tmp_path, versions))
    lines = KnownBugsReport(study.run(tmp_path / "out")).markdown().splitlines()
    assert "| Budget | Kept | Version | Faults, as made | Faults, joined | Bug | Wrong Input | No label |" in lines
    assert "| 100% | 5 | Full suite | 3 | 2 | 3 | 1 | 1 |" in lines
    assert "| 50% | 2 | Selected | 0 | 0 | 0 | 1 | 1 |" in lines
    assert "| 50% | 2 | Random | 2.00 (2, 2) | 1.50 (1, 2) | 2.00 (2, 2) | 0.00 (0, 0) | 0.00 (0, 0) |" in lines
    assert "| cover | 1 | Selected | 1 | 1 | 1 | 0 | 0 |" in lines
    assert "| 12.5% | 1 | Length matched random | 1 | 1 | 1 | 0 | 0 |" in lines
    assert any(
        line.startswith("5 tests, of which 4 carry a hand label. Labels that mark a real fault: Bug.") for line in lines
    )


def test_draws_of_different_sizes_show_the_spread_of_their_size(tmp_path: Path) -> None:
    versions = [_version("random", 1, "a"), _version("random", 2, "a", "b", "c")]
    study = KnownBugsStudy(_recording(tmp_path / "rec"), _labels(), _selection(tmp_path, versions))
    lines = KnownBugsReport(study.run(tmp_path / "out")).markdown().splitlines()
    assert any(line.startswith("| 50% | 2.00 (1, 3) | Random | 2.00 (1, 3) |") for line in lines)


def test_the_minimum_cover_run_is_read_without_its_original_group(tmp_path: Path) -> None:
    path = tmp_path / "selection.json"
    groups = {"Original": {"tests": [_id(name) for name in OUTCOMES]}, "Select": {"tests": [_id("a"), _id("d")]}}
    path.write_text(json.dumps({"selection": {"objective": "tests"}, "passing_only": False, "groups": groups}))
    saved = SavedSelection.load(path)
    assert [(v.version, v.budget, v.draw, v.tests) for v in saved.versions] == [
        ("Select", "cover", 0, (_id("a"), _id("d")))
    ]
    result = KnownBugsStudy(_recording(tmp_path / "rec"), _labels(), saved).run(tmp_path / "out")
    assert "| cover | 2 | Select | 1 | 1 | 1 | 1 | 0 |" in (tmp_path / "out" / "report.md").read_text().splitlines()
    assert result["summary"][0]["draws"] == 1


def test_draws_are_grouped_by_budget_and_version_in_the_order_saved(tmp_path: Path) -> None:
    versions = [_version("selected", 0, "a"), _version("random", 1, "a"), _version("random", 2, "b")]
    versions += [_version("selected", 0, "b", budget=0.25), _version("random", 1, "c", budget=0.25)]
    draws = _selection(tmp_path, versions).draws()
    assert [(group[0].budget, group[0].version, len(group)) for group in draws] == [
        (0.5, "selected", 1),
        (0.5, "random", 2),
        (0.25, "selected", 1),
        (0.25, "random", 1),
    ]


def test_labels_for_a_test_the_recording_lacks_stop_the_study(tmp_path: Path) -> None:
    labels = _labels(**{_id("gone"): {"label": "Wrong Input"}})
    study = KnownBugsStudy(_recording(tmp_path / "rec"), labels, _selection(tmp_path, [_version("selected", 0, "a")]))
    with pytest.raises(LabelError, match="suite.Api.gone` has a label but is not a test of the suite"):
        study.run(tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_saved_version_with_a_test_the_recording_lacks_stops_the_study(tmp_path: Path) -> None:
    selection = _selection(tmp_path, [_version("selected", 0, "a", "gone")])
    with pytest.raises(ValueError, match="such as suite.Api.gone"):
        KnownBugsStudy(_recording(tmp_path / "rec"), _labels(), selection).run(tmp_path / "out")
