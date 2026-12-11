"""Small made up hand ins, kill tables and scores shared by the arm tests."""

import json
from pathlib import Path
from typing import Any

from lesstests.arms.handin import BlindLevel, FaultSetRef, Origin, SizeLimits, SuiteSize
from lesstests.arms.scoring import ArmKind, ArmScore, KillTable, KillTables

LIMITS = SizeLimits(tests=2, lines=50, line_length=140)
MUTANTS = FaultSetRef("mutants", Origin.MADE_HERE, "made-up generator")
ANSWERS = FaultSetRef("answers", Origin.MADE_HERE, "lesstests fault-plan")
PUBLIC = FaultSetRef("benchmark", Origin.PUBLIC, "made-up benchmark")
POOL = ("t1", "t2", "t3", "t4")


def manifest(**changes: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "system": "petstore",
        "model": "opus",
        "run": 1,
        "level": "could not",
        "limits": {"tests": 2, "lines": 50},
        "size": {"tests": 2, "lines": 40, "longest_line": 90},
        "fault_sets": [
            {"name": "answers", "origin": "made here", "made_by": "lesstests fault-plan"},
            {"name": "benchmark", "origin": "public", "made_by": "made-up benchmark"},
        ],
        "tests": ["blind.PetTest#a", "blind.PetTest#b"],
        "target": "src/test/java/blind",
    }
    raw.update(changes)
    return raw


def handin_folder(root: Path, **changes: Any) -> Path:
    folder = root / "handin"
    (folder / "suite").mkdir(parents=True)
    (folder / "suite" / "PetTest.java").write_text("class PetTest {}\n")
    (folder / "manifest.json").write_text(json.dumps(manifest(**changes)))
    return folder


def tables(public: bool = True) -> KillTables:
    """Ten mutants and four answers. t1 and t2 together catch the most, the old suite catches all but one mutant."""
    mutants = {f"m{i}": frozenset({"t1"}) for i in range(5)}
    mutants |= {f"m{i}": frozenset({"t2"}) for i in range(5, 8)}
    mutants |= {"m8": frozenset({"t3", "t4"}), "m9": frozenset()}
    answers = {"a0": frozenset({"t1"}), "a1": frozenset({"t3"}), "a2": frozenset({"t4"}), "a3": frozenset({"t4"})}
    found = [KillTable(MUTANTS, mutants), KillTable(ANSWERS, answers)]
    if public:
        found.append(KillTable(PUBLIC, {"b0": frozenset({"t1"}), "b1": frozenset({"t2"})}))
    return KillTables(tuple(found), POOL)


def blind(model: str, run: int, mutants: int, answers: int, **changes: Any) -> ArmScore:
    """A valid blind run that catches the first `mutants` and `answers` faults of each set."""
    values: dict[str, Any] = {
        "name": f"petstore-{model}-{run}",
        "kind": ArmKind.BLIND,
        "size": SuiteSize(2, 40, 90),
        "caught": {
            "mutants": frozenset(f"m{i}" for i in range(mutants)),
            "answers": frozenset(f"a{i}" for i in range(answers)),
            "benchmark": frozenset(),
        },
        "healthy_passed": 5,
        "healthy_runs": 5,
        "model": model,
        "run": run,
        "level": BlindLevel.COULD_NOT,
        "limits": LIMITS,
    }
    values.update(changes)
    return ArmScore(**values)
