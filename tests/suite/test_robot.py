import sys
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from lesstests.suite.robot import RobotCases


def _suite(*names: str) -> SimpleNamespace:
    tests = [SimpleNamespace(source=Path("tests/pets.robot"), name=name) for name in names]
    return SimpleNamespace(tests=tests, all_tests=tests, suites=[], remove_empty_suites=lambda: None)


def test_literal_name_and_retry_outcome(tmp_path: Path) -> None:
    suite = _suite("Account exact", "Account *", "Account [a]", "Account ?")
    cases = RobotCases(None, ["robot/tests/pets.robot#Account *"])
    cases.visit_suite(suite)
    assert [test.name for test in suite.tests] == ["Account *"]
    test = suite.tests[0]
    for status in ("FAIL", "PASS"):
        cases.start_test(test, None)
        cases.end_test(test, SimpleNamespace(status=status))
    report = tmp_path / "report.xml"
    cases.finish(0, report)
    (row,) = ElementTree.parse(report).getroot().findall("testcase")
    assert row.attrib == {"classname": "robot/tests/pets.robot", "name": "Account *"}

    # Repair counts this as red, unless the full run needed a retry too.
    assert [child.tag for child in row] == ["flakyFailure"]


def test_folder_suites_are_selected_without_the_all_tests_of_robot_6_1() -> None:
    """Requirement: Robot before 6.1 has no all_tests. It logs the error and runs every test."""
    first, second = _suite("A", "B"), _suite("C")
    second.tests[0].source = Path("tests/owners.robot")
    folder = SimpleNamespace(tests=[], suites=[first, second], remove_empty_suites=lambda: None)
    for suite in (first, second):
        del suite.all_tests
    cases = RobotCases(None, ["robot/tests/pets.robot#B", "robot/tests/owners.robot#C"])
    cases.visit_suite(folder)
    assert [test.name for suite in folder.suites for test in suite.tests] == ["B", "C"]


def test_missing_repeated_or_misordered_names_never_publish_a_report(tmp_path: Path) -> None:
    ids = ["robot/tests/pets.robot#A", "robot/tests/pets.robot#B"]
    for names in [("A",), ("A", "A", "B"), ("B", "A")]:
        cases = RobotCases(None, ids)
        suite = _suite(*names)
        cases.visit_suite(suite)
        assert not suite.tests
        with pytest.raises(ValueError):
            cases.finish(0, tmp_path / "report.xml")
        assert not (tmp_path / "report.xml").exists()


def test_listener_maps_failure_and_skip_and_refuses_a_false_green(tmp_path: Path) -> None:
    cases = RobotCases(None, None)
    tests = _suite("a", "b").tests
    for test, status in zip(tests, ("FAIL", "SKIP"), strict=True):
        cases.start_test(test, None)
        cases.end_test(test, SimpleNamespace(status=status))
    assert list(cases.results.values()) == ["failed", "skipped"]
    with pytest.raises(ValueError, match="disagrees"):
        cases.finish(0, tmp_path / "report.xml")
    cases.finish(1, tmp_path / "report.xml")
    root = ElementTree.parse(tmp_path / "report.xml")
    assert root.find("testcase/failure") is not None
    assert root.find("testcase/skipped") is not None


def test_pabot_refused_before_importing_robot(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PABOTQUEUEINDEX", "1")
    monkeypatch.setattr(sys, "argv", ["robot", "--control", "7702", "--", "tests"])
    with pytest.raises(SystemExit) as stopped:
        RobotCases.main()
    assert stopped.value.code == 2 and "Pabot" in capsys.readouterr().err
