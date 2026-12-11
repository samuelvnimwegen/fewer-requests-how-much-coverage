"""Small made up hand ins, kill tables and scores shared by the arm tests."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from lesstests.arms.handin import BlindLevel, FaultSetRef, Origin, SizeLimits, SuiteSize
from lesstests.arms.scoring import ArmKind, ArmScore, KillTable, KillTables

DATA = Path(__file__).parent / "arms" / "data"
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
        "size": {"tests": 2, "cases": 2, "lines": 40, "long_lines": 0},
        "fault_sets": [
            {"name": "answers", "origin": "made here", "made_by": "lesstests fault-plan"},
            {"name": "benchmark", "origin": "public", "made_by": "made-up benchmark"},
        ],
    }
    raw.update(changes)
    return raw


def handin_folder(root: Path, **changes: Any) -> Path:
    folder = root / "handin"
    (folder / "suite").mkdir(parents=True)
    (folder / "suite" / "PetTest.java").write_text("class PetTest {}\n")
    (folder / "manifest.json").write_text(json.dumps(manifest(**changes)))
    return folder


def tables(public: bool = True, complete: bool = True) -> KillTables:
    """Ten mutants and four answers. t1 and t2 together catch the most, the old suite catches all but one mutant.

    Returns:
        The kill tables.
    """
    mutants = {f"m{i}": frozenset({"t1"}) for i in range(5)}
    mutants |= {f"m{i}": frozenset({"t2"}) for i in range(5, 8)}
    mutants |= {"m8": frozenset({"t3", "t4"}), "m9": frozenset()}
    answers = {"a0": frozenset({"t1"}), "a1": frozenset({"t3"}), "a2": frozenset({"t4"}), "a3": frozenset({"t4"})}
    found = [KillTable(MUTANTS, mutants), KillTable(ANSWERS, answers, complete)]
    if public:
        found.append(KillTable(PUBLIC, {"b0": frozenset({"t1"}), "b1": frozenset({"t2"})}))
    return KillTables(tuple(found), POOL)


def blind(model: str, run: int, mutants: int, answers: int, **changes: Any) -> ArmScore:
    """A valid blind run that catches the first `mutants` and `answers` faults of each set and misses the rest.

    Returns:
        The score.
    """
    caught = {
        "mutants": frozenset(f"m{i}" for i in range(mutants)),
        "answers": frozenset(f"a{i}" for i in range(answers)),
        "benchmark": frozenset(),
    }
    every = {"mutants": 10, "answers": 4, "benchmark": 2}
    values: dict[str, Any] = {
        "name": f"petstore-{model}-{run}",
        "kind": ArmKind.BLIND,
        "size": SuiteSize(2, 2, 40, 0),
        "caught": caught,
        "missed": {name: frozenset(f"{name[0]}{i}" for i in range(n)) - caught[name] for name, n in every.items()},
        "healthy_passed": 5,
        "healthy_runs": 5,
        "model": model,
        "run": run,
        "level": BlindLevel.COULD_NOT,
        "limits": LIMITS,
    }
    values.update(changes)
    return ArmScore(**values)


def fineract_line(
    mutant: str, status: str = "valid", hit: bool = True, killed: bool = True, earlier_hit: bool | None = None
) -> dict[str, Any]:
    """One line of a K18 kill table. A killed mutant fails one test, and `hit` says if that test ran the place.

    `earlier_hit` adds a first attempt whose failing test did or did not run the place.

    Returns:
        The line.
    """
    tests = [{"test": "Small.t1", "verdict": "failed" if killed else "passed", "hit": hit}]
    failed = {"test": "Small.t1", "verdict": "failed", "hit": earlier_hit}
    earlier = [] if earlier_hit is None else [{"tests": [failed]}]
    killers = ["Small.t1"] if killed and status == "valid" else []
    return {"id": mutant, "status": status, "attempts": [*earlier, {"tests": tests}], "killers": killers}


def fineract_run(root: Path, name: str, first: Sequence[dict], second: Sequence[dict] = (), **summary: Any) -> Path:
    """A run folder of the K27 Fineract scorer with its summary and its copy, kit size output and kill tables.

    Returns:
        The run folder.
    """
    evidence = root / name / "score.x1"
    (evidence / "first").mkdir(parents=True)
    for part, lines in (("first", first), ("second", second)):
        if lines:
            (evidence / part).mkdir(exist_ok=True)
            (evidence / part / "kills.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    for run in (1, 2, 3):
        (evidence / "first" / f"healthy-{run}.jsonl").write_text('{"verdict": "passed"}\n')
    size = "New class: Small\n  methods 7\n  cases   8\n  lines   199  (Small.java 199)\n"
    (evidence / "size.txt").write_text(size + "Limits are 8 test methods, 8 cases and 242 counted lines.\n")
    raw = {"run": name, "evidence": "score.x1", "state": "scored", "healthy_passes": 3, "size_pass": True}
    raw |= {"first_strict": 1, "first_loose": 1, "strict": 1, "loose": 1, "denominator": len(first)} | summary
    (root / name / "fineract-summary.json").write_text(json.dumps(raw))
    (evidence / "summary.json").write_text(json.dumps(raw))
    return root / name
