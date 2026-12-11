import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from fake_arms import DATA, fineract_line, fineract_run

from lesstests.arms.handin import FaultSetRef, Origin
from lesstests.arms.scoring import ArmKind, KillTable, KillTables
from lesstests.arms.study import ArmStudy
from lesstests.arms.table import ArmTable
from lesstests.cli import main


def booker_study(tmp_path: Path, **changes: Any) -> Path:
    """A study of the real Booker files, with the mutant table cut to a sample file.

    Returns:
        The path of the study file.
    """
    shutil.copytree(DATA, tmp_path / "data")
    (tmp_path / "data" / "sample.json").write_text(json.dumps({"seed": 27, "sample": ["M0046", "M0047", "M0050"]}))
    raw: dict[str, Any] = {
        "system": "booker",
        "limits": {"tests": 9, "lines": 125, "cases": 9},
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

    # The test sample holds three mutants and the design asks a hundred, so keeps and beats wait.
    wait = "pending: mutants holds 3 old catches, the design asks 100"
    assert row.endswith(f"| yes | {wait} | {wait} | {wait} |")
    assert "| 9 | mutants | 3 |" in text
    assert "| opus | 1 | 1 | 0 | 0 | 1 | 3, 3, 3 |" in text


def test_booker_counts_the_tests_that_run(tmp_path: Path) -> None:
    """Requirement: Ten tests at run time break a limit of nine even when the source holds eight."""
    study = booker_study(tmp_path)
    summary = tmp_path / "data" / "booker" / "booker-opus-1" / "SUMMARY.json"
    summary.write_text(json.dumps({**json.loads(summary.read_text()), "tests_at_run_time": 10}))
    text = ArmStudy(study).table().markdown(picks=1)
    row = next(line for line in text.splitlines() if line.startswith("| booker-opus-1 |"))
    assert row.split(" | ")[3:5] == ["8", "10"]
    assert " | no | no | no | no |" in row


def test_an_empty_sample_file_is_refused(tmp_path: Path) -> None:
    """Requirement: A sample object with no list of ids fails with a clear message."""
    study = booker_study(tmp_path)
    (tmp_path / "data" / "sample.json").write_text(json.dumps({"seed": 27}))
    with pytest.raises(ValueError, match="holds no list of fault ids"):
        ArmStudy(study).table()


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
        "fault_sets": [{**answers, "format": "csv", "only": "data/only.txt"}],
        "scores": [{"path": "scores/standin-scorer-1", "format": "fastapi", "kind": "pasted suite"}],
        "selection": "selection.json",
    }
    (tmp_path / "study.json").write_text(json.dumps(raw))
    text = ArmStudy(tmp_path / "study.json").table().markdown(picks=2)
    rows = [line.split(" | ")[:2] for line in text.splitlines() if line.startswith(("| standin", "| Select"))]
    assert rows == [["| standin-scorer-1", ArmKind.PASTED.value], ["| Select", ArmKind.REDUCE.value]]
    assert "wrong_answers of 1 (made here)" in text


FINERACT = {"system": "fineract", "limits": {"tests": 8, "lines": 242, "cases": 8}}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"scores": [{"path": "data/booker/booker-opus-1", "format": "pdf"}]},
            "field format: must be one of fastapi, booker, fineract, not 'pdf'",
        ),
        (FINERACT, "booker-opus-1 is a booker score, the study is of fineract"),
        ({"system": "petstore"}, "names no system petstore"),
        ({"limits": {"tests": 9, "lines": 125, "cases": 10}}, "differ from the kit limits"),
        ({"limits": {"tests": 9, "lines": 125}}, "differ from the kit limits"),
        (
            {"scores": [{"path": "data/booker/booker-opus-1", "format": "booker", "saw": "maybe"}]},
            "Score entry booker-opus-1, field saw: must be one of yes, no, not 'maybe'",
        ),
        (
            {"scores": [{"path": "data/booker/booker-opus-1", "format": "booker", "inside_kit": True}]},
            "field inside_kit: must be one of yes, no, not True",
        ),
    ],
)
def test_study_refuses_what_it_cannot_read(tmp_path: Path, changes: dict, message: str) -> None:
    """Requirement: Unknown or foreign score formats, unknown systems, waived limits and odd audit answers fail."""
    with pytest.raises(ValueError, match=message):
        ArmStudy(booker_study(tmp_path, **changes)).table()


def test_the_complete_flag_of_a_kill_table_must_be_a_boolean(tmp_path: Path) -> None:
    """Requirement: A kill table marked complete with the text false is refused, not read as complete."""
    table = {"name": "mutants", "origin": "made here", "made_by": "x", "kills": "data/booker-table.json"}
    sets = [{**table, "complete": "false"}]
    with pytest.raises(ValueError, match="Fault set mutants, field complete: must be true or false, not 'false'"):
        ArmStudy(booker_study(tmp_path, fault_sets=sets)).table()


def test_study_refuses_an_unknown_kill_table_format(tmp_path: Path) -> None:
    """Requirement: A kill table in an unknown format fails clearly."""
    sets = [{"name": "m", "origin": "made here", "made_by": "x", "kills": "data/booker-table.json", "format": "xml"}]
    with pytest.raises(ValueError, match="Unknown kill table format xml"):
        ArmStudy(booker_study(tmp_path, fault_sets=sets)).table()


def test_a_set_made_here_outside_the_design_is_refused(tmp_path: Path) -> None:
    """Requirement: The reviewer's guard table with fault g1 is refused as made here and shown as public."""
    shutil.copytree(DATA, tmp_path / "data")
    made = {"origin": "made here", "made_by": "K27"}
    mutants = {"name": "mutants", "kills": "data/fastapi-mutants.jsonl", **made}
    answers = {"name": "wrong_answers", "kills": "data/fastapi-wrong-answers.csv", "format": "csv", **made}
    refs = (FaultSetRef(name, Origin.MADE_HERE, "K27") for name in ("mutants", "wrong_answers"))
    rows, csv = DATA / "fastapi-mutants.jsonl", DATA / "fastapi-wrong-answers.csv"
    first = KillTables.of([KillTable.from_rows(rows, next(refs)), KillTable.from_csv(csv, next(refs))]).pool[0]
    (tmp_path / "data" / "guard.json").write_text(json.dumps([{"id": "g1", "killed_by": [first]}]))
    guard = {"name": "guard", "kills": "data/guard.json", **made}
    score = {"path": "data/fastapi/standin-scorer-1", "format": "fastapi", "model": "opus"}
    study = tmp_path / "study.json"
    study.write_text(json.dumps({"system": "fastapi", "fault_sets": [mutants, answers, guard], "scores": [score]}))
    with pytest.raises(ValueError, match="names no fault set made here called guard"):
        ArmStudy(study).table()
    public = {**guard, "origin": "public"}
    study.write_text(json.dumps({"system": "fastapi", "fault_sets": [mutants, answers, public], "scores": [score]}))
    assert "guard of 1 (public)" in ArmStudy(study).table().markdown(picks=0)


def test_command_writes_a_fineract_table(tmp_path: Path) -> None:
    """Requirement: A Fineract study counts loose catches, says why a run waits or failed, and carries its notes."""
    old = [f"Old.t{i}" for i in range(16)]
    rows = [{"id": f"O{i}", "killed_by": [old[i % 4]]} for i in range(31)]
    (tmp_path / "kills.json").write_text(json.dumps(rows))
    (tmp_path / "ruled.txt").write_text("\n".join(f"O{i}" for i in range(1, 31)) + "\n")
    registry = "run_id\tuser\tcodebase\tmodel\trun_number\tlevel\tstart_utc\tunit\tstate\n"
    registry += "fineract-opus-1\tu1\tfineract\topus\t1\tcould not\tx\tx\tcollected\n"
    registry += "fineract-opus-2\tu2\tfineract\topus\t2\tcould not\tx\tx\tcollected\n"
    registry += "fineract-sol-1\tu3\tfineract\tsol\t1\tcould not\tx\tx\tcollected\n"
    registry += "fineract-neon-1\tmain\tfineract\tneon\t1\tdid not\tx\t\tcollected-no-done\n"
    (tmp_path / "REGISTRY.tsv").write_text(registry)

    # O29 fails only a test that never ran the changed place, so the loose count is 29 and the strict count 28.
    first = [fineract_line(f"O{i}") for i in range(1, 29)]
    first += [fineract_line("O29", hit=False), fineract_line("O30", killed=False)]
    second = [fineract_line("O29", hit=False), fineract_line("O30", killed=False)]
    counts = {"first_strict": 28, "first_loose": 29, "strict": 28, "loose": 29}
    fineract_run(tmp_path / "runs", "fineract-opus-1", first, second, **counts)
    fineract_run(tmp_path / "runs", "fineract-opus-2", first, second, **counts)
    failed = fineract_run(tmp_path / "runs", "fineract-sol-1", [], state="healthy failed", healthy_passes=2)
    (failed / "score.x1" / "first" / "healthy-1.jsonl").write_text('{"verdict": "failed"}\n')
    (tmp_path / "runs" / "fineract-neon-1").mkdir()
    study = {
        "system": "fineract",
        "pool": old,
        "registry": "REGISTRY.tsv",
        "fault_sets": [
            {"name": "mutants", "origin": "made here", "made_by": "K18", "kills": "kills.json", "only": "ruled.txt"}
        ],
        "scores": [
            {
                "path": "runs/fineract-opus-1",
                "format": "fineract",
                "saw": "no",
                "inside_kit": "yes",
                "inside_note": "x|y",
            },
            {"path": "runs/fineract-opus-2", "format": "fineract", "note": "saw a pass line"},
            {"path": "runs/fineract-sol-1", "format": "fineract"},
            {"path": "runs/fineract-neon-1", "format": "fineract"},
            {"path": "runs/fineract-sol-3", "format": "fineract", "model": "sol", "run": 3},
        ],
        "model_notes": {"opus": "The opus runs are not fully independent."},
    }
    (tmp_path / "study.json").write_text(json.dumps(study))
    out = tmp_path / "ARM-TABLE.md"
    main(["arm-table", str(tmp_path / "study.json"), "--out", str(out), "--picks", "3"])
    text = out.read_text()
    found = {line.split(" | ")[0][2:]: line for line in text.splitlines() if line.startswith("| fineract-")}
    cells = found["fineract-opus-1"].split(" | ")
    assert cells[1:6] == ["blind rewrite", "could not", "no", "yes (note 1)", "7"]
    assert "1. fineract-opus-1, stayed inside the kit: x\\|y" in text
    assert cells[6:10] == ["8", "199", "3 of 3", "29 (strict 28, the counts differ)"]
    assert found["fineract-opus-1"].endswith("| yes | yes | no | no |")
    assert found["fineract-opus-2"].split(" | ")[2] == "could not, saw a pass line"
    assert found["fineract-sol-1"].split(" | ")[3:10] == ["not reported", "not reported", "7", "8", "199", "2 of 3", ""]
    assert found["fineract-sol-1"].endswith("| no | no | no | no |")
    neon = found["fineract-neon-1"].split(" | ")
    unknown = ["not reported", "not reported", "", "", "", "", ""]
    assert neon[2:10] == ["did not, collected at the limit, one pass", *unknown]
    assert neon[-4:] == ["pending: run not scored yet", "pending", "pending", "pending |"]
    assert found["fineract-sol-3"].endswith("| pending: run not scored yet | pending | pending | pending |")
    assert "Marked runs: fineract-opus-2 (saw a pass line), fineract-neon-1 (collected at the limit" in text
    assert "| opus | 2 | 2 | 2 | 0 | 0 | 29, 29, 29 (strict 28, 28, 28) |" in text
    assert "| opus without marked runs | 1 | 1 | 1 | 0 | 0 | 29, 29, 29 (strict 28, 28, 28) |" in text
    assert "Every pair is pending: not every run was fully measured on mutants." in text
    assert "* opus against sol: pending (spread mutants 0 against not known yet)" in text
    assert "* sol against neon: pending (spread not known yet)" in text
    assert text.count("The opus runs are not fully independent.") == 3


def fineract_study(tmp_path: Path, scores: list[dict], models: list[str]) -> Path:
    """A Fineract study of 30 ruled mutants with a registry row for each of `models`, like `sol-1`.

    Returns:
        The path of the study file.
    """
    old = [f"Old.t{i}" for i in range(4)]
    tmp_path.mkdir()
    (tmp_path / "kills.json").write_text(json.dumps([{"id": f"O{i}", "killed_by": [old[i % 4]]} for i in range(31)]))
    (tmp_path / "ruled.txt").write_text("\n".join(f"O{i}" for i in range(1, 31)))
    registry = "run_id\tuser\tcodebase\tmodel\trun_number\tlevel\tstart_utc\tunit\tstate\n"
    for name in models:
        model, run = name.split("-")
        registry += f"fineract-{name}\tu\tfineract\t{model}\t{run}\tcould not\tx\tx\tcollected\n"
    (tmp_path / "REGISTRY.tsv").write_text(registry)
    for name in models:
        lines = [fineract_line(f"O{i}") for i in range(1, 31)]
        fineract_run(tmp_path / "runs", f"fineract-{name}", lines, first_strict=30, first_loose=30, strict=30, loose=30)
    sets = [{"name": "mutants", "origin": "made here", "made_by": "K18", "kills": "kills.json", "only": "ruled.txt"}]
    entries = [{"path": f"runs/fineract-{name}", "format": "fineract"} for name in models]
    study = {"system": "fineract", "pool": old, "registry": "REGISTRY.tsv", "fault_sets": sets}
    (tmp_path / "study.json").write_text(json.dumps({**study, "scores": entries + scores}))
    return tmp_path / "study.json"


def test_a_planned_run_without_a_registry_row_counts_with_the_model_the_study_gives(tmp_path: Path) -> None:
    """Requirement: A listed run that waits for its registry row keeps its model, so its totals and pairs wait too."""
    planned = {"path": "runs/fineract-sol-3", "format": "fineract", "model": "sol", "run": 3}
    text = ArmStudy(fineract_study(tmp_path / "a", [planned], ["opus-1", "fable-1", "sol-1"])).table().markdown(picks=1)
    assert "| sol | 2 | 1 | 1 | 0 | 1 | 30, 30, 30 over 1 of 2 runs (strict 30, 30, 30) |" in text
    assert "* opus against fable: no clear difference" in text
    assert "* opus against sol: pending" in text and "* fable against sol: pending" in text
    assert "A blank level means the study gives no registry level for that blind run." in text
    with pytest.raises(ValueError, match="fineract-sol-3 has no model in the registry or the study"):
        ArmStudy(fineract_study(tmp_path / "b", [{"path": "runs/fineract-sol-3", "format": "fineract"}], [])).table()

    # A blank model in the registry would drop the run out of the totals just the same.
    blank = fineract_study(tmp_path / "e", [], ["sol-1"])
    registry = tmp_path / "e" / "REGISTRY.tsv"
    registry.write_text(registry.read_text().replace("\tsol\t", "\t \t"))
    with pytest.raises(ValueError, match="fineract-sol-1 has no model in the registry or the study"):
        ArmStudy(blank).table()


def registered(tmp_path: Path, **changes: Any) -> Path:
    """A Fineract study of sol-1 and opus-1 whose sol-1 entry carries `changes`.

    Returns:
        The path of the study file.
    """
    study = fineract_study(tmp_path, [], ["sol-1", "opus-1"])
    raw = json.loads(study.read_text())
    raw["scores"][0] |= changes
    study.write_text(json.dumps(raw))
    return study


@pytest.mark.parametrize(
    ("field", "value", "known"),
    [("run", 2, "1"), ("model", "opus", "'sol'"), ("kind", "pasted suite", "'blind rewrite'")],
)
def test_the_registry_is_the_one_source_of_who_a_run_is(tmp_path: Path, field: str, value: Any, known: str) -> None:
    """Requirement: An entry may repeat the model, run and kind of its registry row, and a value that differs stops."""
    problem = f"Score entry fineract-sol-1, field {field}: the registry gives {known}"
    with pytest.raises(ValueError, match=re.escape(problem)):
        ArmStudy(registered(tmp_path / "a", **{field: value})).table()

    # The registry spells the model in lower case, so another case is the same model.
    same = registered(tmp_path / "b", kind="blind rewrite", model="SOL", run=1)
    assert "| sol | 1 | 1 | 1 | 0 | 0 |" in ArmStudy(same).table().markdown(picks=1)


def test_a_registered_run_whose_folder_is_missing_stops_the_study(tmp_path: Path) -> None:
    """Requirement: A wrong path to a registered run is no planned run and no void run, and the error gives the path."""
    for changes in ({}, {"void": "bridge broken"}):
        study = registered(tmp_path / str(len(changes)), path="lost/fineract-sol-1", **changes)
        missing = tmp_path / str(len(changes)) / "lost" / "fineract-sol-1"
        with pytest.raises(ValueError, match=re.escape(f"the registry has the run, but {missing} is missing")):
            ArmStudy(study).table()


def test_two_entries_cannot_point_at_one_folder(tmp_path: Path) -> None:
    """Requirement: A link to a listed folder cannot count its score a second time."""
    study = booker_study(tmp_path)
    raw = json.loads(study.read_text())
    (tmp_path / "data" / "alias").mkdir()
    (tmp_path / "data" / "alias" / "booker-opus-1").symlink_to(tmp_path / "data" / "booker" / "booker-opus-1")
    raw["scores"][0]["model"] = "opus"
    raw["scores"] += [{"path": "data/alias/booker-opus-1", "format": "booker", "model": "opus"}]
    del raw["registry"]
    study.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="entries data/booker/booker-opus-1 and data/alias/booker-opus-1 point at the"):
        ArmStudy(study).table()


def test_a_folder_must_be_reached_under_its_own_name(tmp_path: Path) -> None:
    """Requirement: A link under another name cannot turn a registered blind score into a control."""
    study = booker_study(tmp_path)
    raw = json.loads(study.read_text())
    (tmp_path / "data" / "pasted-suite").symlink_to(tmp_path / "data" / "booker" / "booker-opus-1")
    raw["scores"] = [{"path": "data/pasted-suite", "format": "booker", "kind": "pasted suite"}]
    study.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="Score entry data/pasted-suite leads to booker-opus-1, so it needs that name"):
        ArmStudy(study).table()


def test_a_run_of_another_codebase_cannot_stand_for_a_fineract_run(tmp_path: Path) -> None:
    """Requirement: A path to a registered run of another system stops with the entry, so it never reads as pending."""
    study = fineract_study(tmp_path / "a", [{"path": "runs/booker-opus-1", "format": "fineract"}], ["sol-1"])
    registry = tmp_path / "a" / "REGISTRY.tsv"
    registry.write_text(registry.read_text() + "booker-opus-1\tu\tbooker\topus\t1\tcould not\tx\tx\tcollected\n")
    (tmp_path / "a" / "runs" / "booker-opus-1").mkdir()
    with pytest.raises(ValueError, match="booker-opus-1: the registry has a booker run, the study is of fineract"):
        ArmStudy(study).table()


def test_a_booker_score_cannot_be_void_or_missing(tmp_path: Path) -> None:
    """Requirement: Only a Fineract run folder is its score folder, so Booker refuses a void and names a lost score."""
    study = booker_study(tmp_path)
    raw = json.loads(study.read_text())
    raw["scores"][0]["void"] = "bridge broken"
    study.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="booker-opus-1, field void: a void attempt is not supported for booker"):
        ArmStudy(study)
    planned = {"path": "data/booker/booker-astra-4", "format": "booker", "model": "astra", "run": 4}
    raw["scores"] = [{"path": "data/booker/booker-opus-1", "format": "booker"}, planned]
    study.write_text(json.dumps(raw))
    missing = tmp_path / "data" / "booker" / "booker-astra-4" / "SUMMARY.json"
    with pytest.raises(ValueError, match=re.escape(f"Score entry booker-astra-4: {missing} is missing")):
        ArmStudy(study).table()


@pytest.mark.parametrize("field", ["path", "format"])
def test_a_score_entry_without_path_or_format_is_refused(tmp_path: Path, field: str) -> None:
    """Requirement: Path and format are required, so a missing one stops with its name and not a bare key error."""
    entry = {key: value for key, value in {"path": "runs/fineract-sol-1", "format": "fineract"}.items() if key != field}
    with pytest.raises(ValueError, match=f"needs the field {field}"):
        ArmStudy(fineract_study(tmp_path / "a", [entry], []))


@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [
        ("model", " ", "field model: must be text with more than spaces, not ' '"),
        ("void", "", "field void: must be text with more than spaces, not ''"),
        ("note", None, "field note: must be text with more than spaces, not None"),
        ("run", 0, "field run: must be a whole number above zero, not 0"),
        ("modle", "sol", "field modle: is not a field of a score entry, not 'sol'"),
        ("saw_note", "z", "field saw_note: needs the answer saw"),
        ("saw", "maybe", "field saw: must be one of yes, no, not 'maybe'"),
        ("kind", "blind rewrite ", "field kind: must be one of blind rewrite, reduce, random pick, old suite"),
    ],
)
def test_a_score_entry_is_checked_before_anything_is_built(
    tmp_path: Path, field: str, value: Any, problem: str
) -> None:
    """Requirement: A blank, null or unknown field stops the study, so no planned or void run drops out quietly."""
    planned = {"path": "runs/fineract-sol-3", "format": "fineract", "model": "sol", field: value}
    study = fineract_study(tmp_path / "s", [planned], ["opus-1", "sol-1"])

    # Without its kill table the study could build nothing, so the error shows the entry is checked first.
    (tmp_path / "s" / "kills.json").unlink()
    with pytest.raises(ValueError, match=re.escape(f"Score entry fineract-sol-3, {problem}")):
        ArmStudy(study).table()


def test_a_model_with_spaces_around_it_is_refused_wherever_it_comes_from(tmp_path: Path) -> None:
    """Requirement: A model is one string, so "sol " cannot become a second Sol row or a pair of Sol with itself."""
    planned = {"path": "runs/fineract-sol-3", "format": "fineract", "model": "sol ", "run": 3}
    with pytest.raises(ValueError, match=re.escape("fineract-sol-3: the model 'sol ' has spaces around it")):
        ArmStudy(fineract_study(tmp_path / "a", [planned], ["opus-1", "sol-1", "sol-2"])).table()
    study = fineract_study(tmp_path / "b", [], ["opus-1", "sol-1"])
    registry = tmp_path / "b" / "REGISTRY.tsv"
    registry.write_text(registry.read_text().replace("\tsol\t", "\t sol\t"))
    with pytest.raises(ValueError, match=re.escape("fineract-sol-1: the model ' sol' has spaces around it")):
        ArmStudy(study).table()


def test_two_counted_runs_cannot_share_a_model_and_run_number(tmp_path: Path) -> None:
    """Requirement: A planned folder cannot count again as a run the registry already names."""
    again = {"path": "runs/fineract-sol-9", "format": "fineract", "model": "sol", "run": 1}
    with pytest.raises(ValueError, match="fineract-sol-1 and fineract-sol-9 are both run 1 of sol"):
        ArmStudy(fineract_study(tmp_path / "a", [again], ["opus-1", "sol-1"])).table()

    # A planned run without a number and a void attempt of the same run still count as before.
    planned = {"path": "runs/fineract-sol-9", "format": "fineract", "model": "sol"}
    void = {"path": "runs/fineract-sol-8", "format": "fineract", "model": "sol", "run": 1, "void": "bridge broken"}
    text = ArmStudy(fineract_study(tmp_path / "b", [planned, void], ["opus-1", "sol-1"])).table().markdown(picks=1)
    assert "| sol | 2 | 1 | 1 | 0 | 1 |" in text


def test_a_study_without_a_registry_shows_its_runs_without_a_model(tmp_path: Path) -> None:
    """Requirement: As before models were checked, a study with no registry keeps its rows and verdicts."""
    study = booker_study(tmp_path)
    study.write_text(json.dumps({k: v for k, v in json.loads(study.read_text()).items() if k != "registry"}))
    text = ArmStudy(study).table().markdown(picks=1)
    row = next(line for line in text.splitlines() if line.startswith("| booker-opus-1 |"))
    assert row.split(" | ")[1:4] == ["blind rewrite", "", "8"] and "| yes | pending: mutants holds 3" in row
    assert "No blind run has a model. Give the study a registry to label them." in text
    legend = next(line for line in text.splitlines() if line.startswith("Kind names"))
    assert legend.endswith(ArmTable.UNLISTED) and ArmTable.HELD not in legend


def test_a_void_attempt_with_a_published_score_is_refused(tmp_path: Path) -> None:
    """Requirement: A void entry cannot hide a run that has a published summary."""
    void = {"path": "runs/fineract-sol-2", "format": "fineract", "void": "bridge broken", "model": "sol", "run": 2}
    study = fineract_study(tmp_path / "a", [void], [])
    assert "fineract-sol-2 (bridge broken)" in ArmStudy(study).table().markdown(picks=1)
    fineract_run(tmp_path / "a" / "runs", "fineract-sol-2", [fineract_line(f"O{i}") for i in range(1, 31)])
    with pytest.raises(ValueError, match="fineract-sol-2 is void in the study but has a published score"):
        ArmStudy(study).table()


def test_a_model_is_one_model_in_any_case(tmp_path: Path) -> None:
    """Requirement: A planned `Sol` joins the registered sol runs, its note and its run number check, in lower case."""
    planned = {"path": "runs/fineract-sol-3", "format": "fineract", "model": "Sol", "run": 3}
    study = fineract_study(tmp_path / "a", [planned], ["opus-1", "sol-1", "sol-2"])
    raw = json.loads(study.read_text())
    study.write_text(json.dumps(raw | {"model_notes": {"Sol": "Not fully\n\nindependent."}}))
    text = ArmStudy(study).table().markdown(picks=1)
    assert "| sol | 3 | 2 | 2 | 0 | 1 |" in text and "| Sol |" not in text and "against Sol" not in text
    assert "* opus against sol: pending (spread mutants 0 against not known yet). Not fully independent." in text
    again = {"path": "runs/fineract-sol-9", "format": "fineract", "model": "SOL", "run": 1}
    with pytest.raises(ValueError, match="fineract-sol-1 and fineract-sol-9 are both run 1 of sol"):
        ArmStudy(fineract_study(tmp_path / "b", [again], ["sol-1"])).table()
