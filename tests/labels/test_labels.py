import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from lesstests.labels.labels import Label, LabelError, LabelFile


def _raw(**tests: Any) -> dict[str, Any]:
    return {"fault_labels": ["Bug"], "groupings": ["as made", "joined"], "tests": tests}


def _bug(as_made: str, joined: str) -> dict[str, Any]:
    return {"label": "Bug", "faults": {"as made": as_made, "joined": joined}}


def _labels() -> LabelFile:
    return LabelFile.from_dict(
        _raw(a=_bug("F1", "F1"), b=_bug("F2", "F1"), c=_bug("F2", "F1"), d={"label": "Wrong Input"}, e={"label": "Odd"})
    )


def test_a_fault_counts_once_however_many_kept_tests_show_it() -> None:
    score = _labels().score(["a", "b", "c", "d", "x"])
    assert score.faults == {"as made": 2, "joined": 1}
    assert score.labelled == {"Bug": 3, "Odd": 0, "Wrong Input": 1}
    assert score.to_dict()["unlabelled"] == 1


def test_a_grouping_can_split_what_another_joins() -> None:
    labels = _labels()
    assert labels.score(["b", "c"]).faults == {"as made": 1, "joined": 1}
    assert labels.score(["a", "b"]).faults == {"as made": 2, "joined": 1}


def test_a_set_without_labelled_tests_keeps_nothing() -> None:
    score = _labels().score(["x", "y"])
    assert score.kept == 2
    assert score.faults == {"as made": 0, "joined": 0}
    assert score.to_dict()["unlabelled"] == 2


def test_a_test_listed_twice_counts_once() -> None:
    assert _labels().score(["a", "a"]).to_dict() == _labels().score(["a"]).to_dict()


def test_fault_labels_come_first_then_the_others_in_order() -> None:
    labels = _labels()
    assert labels.labels == ("Bug", "Odd", "Wrong Input")
    assert labels.tests == ["a", "b", "c", "d", "e"]
    assert labels.shows_fault("a") and not labels.shows_fault("d") and not labels.shows_fault("x")


def test_load_keeps_the_hash_of_the_file_and_ignores_notes(tmp_path: Path) -> None:
    raw = _raw(a={**_bug("F1", "F1"), "note": "answers 200"})
    path = tmp_path / "labels.json"
    path.write_text(json.dumps({"about": "by hand", **raw}))
    labels = LabelFile.load(path)
    assert labels.digest == hashlib.sha256(path.read_bytes()).hexdigest()
    assert labels.score(["a"]).faults == {"as made": 1, "joined": 1}


def test_a_labelled_test_outside_the_suite_is_refused() -> None:
    labels = _labels()
    labels.require(["a", "b", "c", "d", "e", "f"])
    with pytest.raises(LabelError, match="`e` has a label but is not a test of the suite"):
        labels.require(["a", "b", "c", "d"])


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"faults": {"as made": "F1", "joined": "F1"}}, "`a` has no label but names a fault"),
        ({"label": ""}, "`a` has no label$"),
        ({"label": "Wrong Input", "faults": {"as made": "F1"}}, "its label Wrong Input marks no real fault"),
        ({"label": "Bug"}, "names no fault under grouping `as made`"),
        ({"label": "Bug", "faults": {"as made": "F1"}}, "names no fault under grouping `joined`"),
        ({"label": "Bug", "faults": {"as made": "F1", "joined": ""}}, "names no fault under grouping `joined`"),
        ({"label": "Bug", "faults": {"as made": "F1", "joined": "F1", "x": "F1"}}, "the unknown grouping `x`"),
    ],
)
def test_a_fault_needs_a_fault_label_and_a_fault_label_needs_every_grouping(
    entry: dict[str, Any], message: str
) -> None:
    with pytest.raises(LabelError, match=message):
        LabelFile.from_dict(_raw(a=entry))


def test_every_problem_is_named_at_once() -> None:
    with pytest.raises(LabelError) as error:
        LabelFile.from_dict(_raw(a={"label": "Bug"}, b={"label": "Odd", "faults": {"joined": "F1"}}))
    assert "`a` has the label Bug" in str(error.value)
    assert "`b` names a fault" in str(error.value)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ([], "one JSON object"),
        ({**_raw(), "labels": []}, "unknown key `labels`"),
        ({"groupings": ["g"], "tests": {}}, "`fault_labels` must be a list of names"),
        ({"fault_labels": ["Bug"], "groupings": "g", "tests": {}}, "`groupings` must be a list of names"),
        ({"fault_labels": ["Bug"], "groupings": ["g"], "tests": []}, "`tests` must be an object"),
        (_raw(a="Bug"), "`a` must be an object"),
        (_raw(a={"label": "Bug", "fault": "F1"}), "`a` has the unknown key `fault`"),
        (_raw(a={"label": 3}), "`a` needs a label as text"),
        (_raw(a={"label": "Bug", "faults": ["F1"]}), "`a` needs a label as text"),
        ({"fault_labels": [], "groupings": ["g"], "tests": {}}, "`fault_labels` needs at least one name"),
        ({"fault_labels": ["Bug"], "groupings": ["g", "g"], "tests": {}}, "`groupings` needs at least one name"),
    ],
)
def test_a_file_of_the_wrong_shape_is_refused(raw: Any, message: str) -> None:
    with pytest.raises(LabelError, match=message):
        LabelFile.from_dict(raw)


def test_a_test_named_twice_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "labels.json"
    path.write_text(
        '{"fault_labels": ["Bug"], "groupings": ["g"], "tests": {"a": {"label": "X"}, "a": {"label": "Y"}}}'
    )
    with pytest.raises(LabelError, match="these are named twice: a"):
        LabelFile.load(path)


def test_a_file_that_is_not_json_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "labels.json"
    path.write_text("test,label\n")
    with pytest.raises(LabelError, match="is not JSON"):
        LabelFile.load(path)


def test_labels_built_in_code_are_checked_too() -> None:
    with pytest.raises(LabelError, match="names no fault under grouping `g`"):
        LabelFile(["Bug"], ["g"], {"a": Label("Bug")})
