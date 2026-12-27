import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite import behave
from lesstests.suite.behave import BehaveCases


class Scenario:
    def __init__(self, line: int, name: str = "", row: tuple[str, ...] = ()) -> None:
        self.filename = "features/test.feature"
        self.line = line
        self.name = name
        self._row = SimpleNamespace(cells=row) if row else None
        self.skip = False
        self.status = SimpleNamespace(name="passed")
        self.runs = 0

    def mark_skipped(self) -> None:
        self.skip = True

    def should_run(self, config: object) -> bool:
        return not self.skip

    def run(self, runner: object) -> bool:
        if not self.skip:
            self.runs += 1
        return False


@pytest.mark.parametrize("settings", [{"jobs": 1, "runner": "behave.runner:Runner"}, {}], ids=["1.3", "1.2.6"])
def test_rows_built_during_feature_setup_are_selected_and_runner_is_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: dict[str, object]
) -> None:
    """Behave 1.2.6 has only the serial runner, so it has no settings for jobs or runner."""
    config = SimpleNamespace(dry_run=False, **settings)
    original = Scenario.run

    def run_behave(options: object) -> int:
        assert options is config
        first, second = Scenario(11), Scenario(12)
        for case in (first, second):
            case.run(SimpleNamespace(config=config, aborted=False))
        assert first.runs == 0 and second.runs == 1
        return 0

    api = SimpleNamespace(Configuration=lambda _: config, Scenario=Scenario, run_behave=run_behave)
    monkeypatch.setattr(behave, "import_module", lambda _: api)
    cases = BehaveCases(None, ["behave/features/test.feature#12"])
    code = cases.execute(["features"])
    assert Scenario.run is original
    report = tmp_path / "report.xml"
    cases.finish(code, report)
    (row,) = ElementTree.parse(report).getroot().findall("testcase")
    assert row.attrib == {"classname": "behave/features/test.feature", "name": "12"}


def test_final_attempt_and_duplicate_locations(tmp_path: Path) -> None:
    cases = BehaveCases(None, None)
    case = Scenario(13)
    runner = SimpleNamespace(config=None)
    assert cases.attempt(case, runner, lambda *_: True)
    assert not cases.attempt(case, runner, Scenario.run)
    test = "behave/features/test.feature#13"
    assert cases.results == {test: "passed"}
    report = JUnitReport(tmp_path / "report.xml")
    cases.finish(0, report.path)
    assert report.retried([test], JUnitIds()) == [test]
    with pytest.raises(ValueError, match="Duplicate"):
        cases.attempt(Scenario(13), runner, Scenario.run)


def test_failed_cleanup_and_skipped_scenarios() -> None:
    cases = BehaveCases(None, None)
    runner = SimpleNamespace(config=None)
    skipped = Scenario(3)
    skipped.status.name = "skipped"
    cases.attempt(skipped, runner, Scenario.run)
    cases.attempt(Scenario(4), runner, lambda *_: True)
    assert list(cases.results.values()) == ["skipped", "failed"]


def test_behavex_refused_before_importing_behave(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BEHAVEX_PARALLEL_PROCESSES", "2")
    monkeypatch.setattr(sys, "argv", ["behave", "--control", "7702", "--", "features"])
    with pytest.raises(SystemExit) as stopped:
        BehaveCases.main()
    assert stopped.value.code == 2 and "BehaveX" in capsys.readouterr().err


@pytest.mark.parametrize(("aborted", "remaining"), [(True, False), (False, True), (False, False)])
def test_stop_requires_every_selected_scenario(monkeypatch: pytest.MonkeyPatch, aborted: bool, remaining: bool) -> None:
    config = SimpleNamespace(jobs=1, dry_run=False, runner="behave.runner:Runner", stop=True)
    first, last = Scenario(1), Scenario(2)
    last.status.name = "untested"
    last.skip = not remaining
    feature = SimpleNamespace(walk_scenarios=lambda: [first, last])
    runner = SimpleNamespace(config=config, aborted=aborted, features=[feature])

    def run_behave(options: object) -> int:
        first.run(runner)
        return 1

    monkeypatch.setattr(Scenario, "run", lambda *_: True)
    api = SimpleNamespace(Configuration=lambda _: config, Scenario=Scenario, run_behave=run_behave)
    monkeypatch.setattr(behave, "import_module", lambda _: api)
    cases = BehaveCases(None, None)
    if aborted or remaining:
        with pytest.raises(ValueError, match="Record the full suite again"):
            cases.execute(["--stop", "features"])
    else:
        cases.finish(cases.execute(["--stop", "features"]), None)


@pytest.mark.parametrize(("name", "row"), [("Add a pet", ()), ("Read\t one ", ("dog #1", "200"))])
def test_a_scenario_that_took_the_line_of_a_picked_one_never_runs(name: str, row: tuple[str, ...]) -> None:
    """Requirement: An edited feature must not turn a pick into a green run of another scenario."""
    runner = SimpleNamespace(config=None)
    cases = BehaveCases(None, None)
    cases.attempt(Scenario(4, name, row), runner, Scenario.run)
    (test,) = cases.results
    assert test.startswith("behave/features/test.feature#4 ") and test.splitlines() == [test]

    same = BehaveCases(None, [test])
    same.attempt(Scenario(4, name, row), runner, Scenario.run)
    same.finish(0, None)
    for moved in (Scenario(4, "Delete a pet", row), Scenario(4, name, ("cat", "200"))):
        cases = BehaveCases(None, [test])
        cases.attempt(moved, runner, Scenario.run)
        assert moved.runs == 0
        with pytest.raises(ValueError, match="Record again if the tests changed"):
            cases.finish(0, None)


def test_a_list_from_before_the_titles_still_selects_by_line() -> None:
    test = "behave/features/test.feature#4"
    cases = BehaveCases(None, [test])
    cases.attempt(Scenario(4, "Add a pet"), SimpleNamespace(config=None), Scenario.run)
    cases.finish(0, None)
    assert cases.results == {test: "passed"}
