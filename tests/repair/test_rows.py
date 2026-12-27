"""A pick may name a test whose rows show up one by one in the report. Those rows are no dropped tests."""

from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport

# The names come from real reports of Surefire 3.5.2 and PHPUnit 11.5. The .NET helper writes one per theory.
JUNIT = ["Api#one", "Api#many", "Api#again", "Api#made"]
JUNIT_ROWS = ["many(int)[1]", "many(int)[2]"]
PHP = ["Api#testOne", *(f"Api#testMany with data set {row}" for row in ("#0", "#1", '"a (b) [c]"'))]


def _report(folder: Path, names: list[str]) -> JUnitReport:
    path = folder / "report.xml"
    cases = "".join(f'<testcase classname="Api" name={quoteattr(name)}/>' for name in names)
    path.write_text(f"<testsuite>{cases}</testsuite>")
    return JUnitReport(path)


@pytest.mark.parametrize(
    ("order", "picked", "ran"),
    [
        (JUNIT, JUNIT[1:2], JUNIT_ROWS),
        (JUNIT, JUNIT[2:], ["again()[1]", "again()[2]", "made()[1]", "made()[2]"]),
        (["Api#One", "Api#Many"], ["Api#Many"], ["Many"]),
        (PHP, PHP[2:3], ["testMany with data set #1"]),
        (PHP, PHP[3:], ['testMany with data set "a (b) [c]"']),
    ],
    ids=["surefire", "repeated-and-factory", "xunit", "phpunit-number", "phpunit-name"],
)
def test_the_rows_of_a_picked_test_are_not_dropped_tests(
    tmp_path: Path, order: list[str], picked: list[str], ran: list[str]
) -> None:
    report = _report(tmp_path, ran)
    assert report.outside(picked, order, JUnitIds()) == []
    assert report.red(picked, JUnitIds()) == set()


@pytest.mark.parametrize(
    "order",
    [["Api#one", *(f"Api#{row}" for row in JUNIT_ROWS)], PHP[:3]],
    ids=["surefire", "phpunit"],
)
def test_a_runner_that_runs_every_row_of_a_method_is_named(tmp_path: Path, order: list[str]) -> None:
    """Requirement: If the pick names one row, its other rows count as dropped tests that also ran."""
    report = _report(tmp_path, [test.partition("#")[2] for test in order[1:]])
    assert report.outside(order[2:], order, JUnitIds()) == [order[1]]
