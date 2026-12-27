import shlex
from pathlib import Path
from unittest.mock import Mock

import pytest

from lesstests.repair.runner import CommandRunner, JUnitIds, JUnitReport, PytestIds


@pytest.mark.parametrize("kind", ["failure", "error", "skipped"])
def test_a_later_pass_does_not_hide_a_red_case(tmp_path: Path, kind: str) -> None:
    report = tmp_path / "report.xml"
    report.write_text(
        f'<testsuites><testsuite><testcase classname="A" name="a"><{kind}>why</{kind}></testcase>'
        f"<system-out>{'x' * 100000}</system-out></testsuite>"
        '<testsuite><testcase classname="A" name="a"/><testcase classname="A" name="b">'
        '<system-out><error/></system-out></testcase><testcase classname="B" name="b"><failure/></testcase>'
        "</testsuite></testsuites>"
    )
    assert JUnitReport(report).red(["A#a", "A#a", "A#b"], JUnitIds()) == {"A#a"}


def test_incomplete_xml_after_all_wanted_tests_is_no_result(tmp_path: Path) -> None:
    report = tmp_path / "report.xml"
    report.write_text('<testsuite><testcase classname="A" name="a"/><testcase')
    assert JUnitReport(report).red(["A#a"], JUnitIds()) is None


def test_multiple_node_ids_can_share_a_report_key(tmp_path: Path) -> None:
    report = tmp_path / "report.xml"
    report.write_text('<testcase classname="tests.a" name="t"><error/></testcase>')
    tests = ["tests/a.py::t", "tests.a.py::t"]
    assert JUnitReport(report).red(tests, PytestIds()) == set(tests)


def test_file_only_commands_skip_quoting_ids_and_keep_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    join = Mock(wraps=shlex.join)
    monkeypatch.setattr(shlex, "join", join)
    runner = CommandRunner("cat {file}", tmp_path / "with spaces", JUnitIds())
    assert runner(["A#b", "A#a", "A#b"]) is None
    join.assert_not_called()
    assert (runner.folder / "run-001" / "output.txt").read_text() == "A#b\nA#a\nA#b\n"


def test_repeated_marks_quote_once_and_do_not_expand_an_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    join = Mock(wraps=shlex.join)
    monkeypatch.setattr(shlex, "join", join)
    runner = CommandRunner("printf '%s\\n' {tests} {tests}", tmp_path, JUnitIds())
    tests = ["A#a b", "A#{file}", "A#a b"]
    assert runner(tests) is None
    join.assert_called_once_with(tests)
    assert (tmp_path / "run-001" / "output.txt").read_text().splitlines() == tests * 2


def test_junit_writer_keeps_runner_order_and_literal_ids(tmp_path: Path) -> None:
    report = JUnitReport(tmp_path / "report.xml")
    results = [("Pets#猫 & #", "passed"), ("Pets#two", "skipped"), ("Pets#one", "failed")]
    report.write(iter(results))
    expected = (
        '<testsuite><testcase classname="Pets" name="猫 &amp; #" />'
        '<testcase classname="Pets" name="two"><skipped /></testcase>'
        '<testcase classname="Pets" name="one"><failure /></testcase></testsuite>'
    )
    assert report.path.read_bytes() == expected.encode()
    assert report.red([test for test, _ in results], JUnitIds()) == {"Pets#two", "Pets#one"}
