import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fake_arms import DATA, handin_folder

from lesstests.arms.scoring import ArmKind, UnsupportedSystemError
from lesstests.arms.study import ArmStudy
from lesstests.cli import main


def booker_study(tmp_path: Path, **changes: Any) -> Path:
    """A study of the real Booker files, with the mutant table cut to a sample file."""
    shutil.copytree(DATA, tmp_path / "data")
    (tmp_path / "data" / "sample.json").write_text(json.dumps({"seed": 27, "sample": ["M0046", "M0047", "M0050"]}))
    raw: dict[str, Any] = {
        "system": "booker",
        "limits": {"tests": 9, "lines": 125},
        "registry": "data/REGISTRY.tsv",
        "fault_sets": [
            {
                "name": "mutants",
                "origin": "made here",
                "made_by": "K27 Booker sample",
                "kills": "data/booker-table.json",
                "only": "data/sample.json",
            }
        ],
        "scores": [{"path": "data/booker/booker-opus-1", "format": "booker"}],
    }
    raw.update(changes)
    path = tmp_path / "study.json"
    path.write_text(json.dumps(raw))
    return path


def test_command_writes_the_table_of_real_scores(tmp_path: Path) -> None:
    """Requirement: arm-table reads the Booker score, the registry and the kill table, and writes the table."""
    out = tmp_path / "out" / "booker.md"
    main(["arm-table", str(booker_study(tmp_path)), "--out", str(out), "--picks", "5"])
    text = out.read_text()
    row = next(line for line in text.splitlines() if line.startswith("| booker-opus-1 |"))
    assert row.split(" | ")[1:8] == ["blind rewrite", "could not", "8", "8", "96", "5 of 5", "3"]
    # One old test kills all three sampled mutants, so the best pick of nine also catches three.
    assert row.endswith("| yes | yes | no |")
    assert "| 9 | mutants | 3 |" in text
    assert "| opus | 1 | 1 | 1 | 0 | 0 | 3, 3, 3 |" in text


def test_study_reads_text_samples_csv_tables_and_controls(tmp_path: Path) -> None:
    """Requirement: A text sample file, a CSV kill table, a control kind and a selection all come in."""
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "only.txt").write_text("K19_0006\n")
    shutil.copy(DATA / "fastapi-wrong-answers.csv", tmp_path / "data" / "answers.csv")
    test = "tests/api/routes/test_items.py::test_delete_item"
    (tmp_path / "selection.json").write_text(json.dumps({"groups": {"Select": {"name": "Select", "tests": [test]}}}))
    shutil.copytree(DATA / "fastapi", tmp_path / "scores")
    answers = {"name": "wrong_answers", "origin": "made here", "made_by": "K19", "kills": "data/answers.csv"}
    raw = {
        "system": "fastapi",
        "limits": {"tests": 13, "lines": 222},
        "fault_sets": [{**answers, "format": "csv", "only": "data/only.txt"}],
        "scores": [{"path": "scores/standin-scorer-1", "format": "fastapi", "kind": "pasted suite"}],
        "selection": "selection.json",
    }
    (tmp_path / "study.json").write_text(json.dumps(raw))
    text = ArmStudy(tmp_path / "study.json").table().markdown(picks=2)
    rows = [line.split(" | ")[:2] for line in text.splitlines() if line.startswith(("| standin", "| Select"))]
    assert rows == [["| standin-scorer-1", ArmKind.PASTED.value], ["| Select", ArmKind.REDUCE.value]]
    assert "wrong_answers of 1 (made here)" in text


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"scores": [{"path": "data/booker/booker-opus-1", "format": "pdf"}]}, "Unknown score format pdf"),
        ({"scores": [{"path": "data/booker/booker-opus-1", "format": "fineract"}]}, "no reader yet for Fineract"),
        ({"system": "petstore"}, "no healthy runs for petstore"),
    ],
)
def test_study_refuses_what_it_cannot_read(tmp_path: Path, changes: dict, message: str) -> None:
    """Requirement: An unknown score format, a Fineract score and a system without design numbers fail clearly."""
    with pytest.raises(ValueError, match=message):
        ArmStudy(booker_study(tmp_path, **changes)).table()


def test_study_refuses_an_unknown_kill_table_format(tmp_path: Path) -> None:
    """Requirement: A kill table in an unknown format fails clearly."""
    sets = [{"name": "m", "origin": "made here", "made_by": "x", "kills": "data/booker-table.json", "format": "xml"}]
    with pytest.raises(ValueError, match="Unknown kill table format xml"):
        ArmStudy(booker_study(tmp_path, fault_sets=sets)).table()


def test_score_handin_says_live_scoring_is_not_supported(tmp_path: Path) -> None:
    """Requirement: score-handin checks the folder, then every system answers that live scoring is not supported."""
    with pytest.raises(UnsupportedSystemError, match="petstore: live scoring of a handed in suite is not supported"):
        main(["score-handin", str(handin_folder(tmp_path))])
