from pathlib import Path
from typing import Any

import pytest
from fake_arms import ANSWERS, PUBLIC, handin_folder

from lesstests.arms.handin import HandedInSuite, HandInError
from lesstests.arms.proxy_runner import ProxyAnswersRunner
from lesstests.arms.scoring import RewriteScorer
from lesstests.cli import main
from lesstests.faults.faults import FaultFamily
from lesstests.faults.run import FaultPlan, FaultTrial
from lesstests.record.recording import Recording

DROP = FaultFamily("GET /pets", None, 200, ("id",), "drop")
STATUS = FaultFamily("GET /pets", None, 200, (), "status")


class FakeSession:
    """Test b catches the dropped id, nothing catches the changed status, test a fails one healthy run."""

    def __init__(self) -> None:
        self.runs: list[tuple[str, str]] = []
        self.flaky = ["a"]

    def healthy(self, test: str) -> bool:
        self.runs.append(("healthy", test))
        return not (self.flaky and test.endswith(self.flaky.pop()))

    def pair(self, family: FaultFamily, test: str, confirm: bool = True) -> dict[str, Any]:
        self.runs.append((family.change, test))
        caught = family is DROP and test.endswith("#b")
        return {"verdict": "client error" if caught else "passed"}


def plan(tmp_path: Path) -> FaultPlan:
    trials = [FaultTrial(DROP, ["pets.a"]), FaultTrial(STATUS, ["pets.a"])]
    return FaultPlan(str(tmp_path / "rec"), 1, 3, {}, trials, {}, None, {"pets.a": 1.0})


def test_runner_scores_a_handin_on_the_planned_families(tmp_path: Path) -> None:
    """Requirement: Each family runs every test alone until one catches it, and ids match kills.json."""
    handin = HandedInSuite.load(handin_folder(tmp_path))
    session = FakeSession()
    runner = ProxyAnswersRunner(session, plan(tmp_path), handin.manifest.tests, "answers")
    score = RewriteScorer(runner, healthy_runs=2).score(handin, ["answers"])
    assert score.caught == {"answers": frozenset({"GET /pets|-|200|id|drop"})}
    assert (score.healthy_passed, score.healthy_runs) == (1, 2)
    assert score.harmless is None
    assert ("status", "blind.PetTest#b") in session.runs
    with pytest.raises(ValueError, match="only puts in the changed answers"):
        runner.faults(PUBLIC)
    with pytest.raises(ValueError, match="no harmless change"):
        runner.alarms("x")
    assert runner.faults(ANSWERS) == ("GET /pets|-|200|id|drop", "GET /pets|-|200||status")


def test_overlay_needs_target_and_tests(tmp_path: Path) -> None:
    """Requirement: A Java hand in puts its suite folder at the manifest's target."""
    handin = HandedInSuite.load(handin_folder(tmp_path))
    overlay = ProxyAnswersRunner.overlay(handin)
    assert (overlay.source, overlay.target) == (handin.suite, "src/test/java/blind")
    bare = HandedInSuite.load(handin_folder(tmp_path / "bare", target=None))
    with pytest.raises(HandInError, match="needs `target` and `tests`"):
        ProxyAnswersRunner.overlay(bare)


def test_command_checks_before_it_runs(tmp_path: Path) -> None:
    """Requirement: score-handin refuses other systems and a plan of another system, and asks for --live."""
    recording = Recording(tmp_path / "rec")
    recording.write_meta({"subject": "fineract"})
    path = tmp_path / "plan.json"
    plan(tmp_path).save(path)
    out = tmp_path / "score.json"
    args = ["--plan", str(path), "--fault-set", "answers", "--out", str(out)]
    fastapi = handin_folder(tmp_path / "fastapi", system="fastapi")
    with pytest.raises(ValueError, match="fastapi: not supported for this system yet"):
        main(["score-handin", str(fastapi), *args])
    with pytest.raises(SystemExit, match="The plan is for fineract, the suite for petstore"):
        main(["score-handin", str(handin_folder(tmp_path / "pet")), *args])
    recording.write_meta({"subject": "petstore"})
    with pytest.raises(SystemExit, match="Pass --live"):
        main(["score-handin", str(tmp_path / "pet" / "handin"), *args])
    assert not out.exists()
