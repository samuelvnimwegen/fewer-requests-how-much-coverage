"""A pick may name a test whose rows show up one by one in the report. Those rows are no dropped tests."""

import itertools
import re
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


@pytest.mark.parametrize(
    ("method", "name"),
    [
        # Gradle
        ("GET pets {id} gives a pet", "GET pets {id} gives a pet()"),
        ("GET pets {id}", "GET pets {id}()"),
        ("GET pets {} twice", "GET pets {} twice(int)[1]"),
        ("GET pets (new)", "GET pets (new)()"),
        ("GET pets (new) twice", "GET pets (new) twice(int, List)[1]"),
        # Surefire 3
        ("GET pets {id}", "GET pets {id}"),
        ("GET pets {id}", "GET pets {id}(int)[2]"),
        ("GET pets {id}", "GET pets {id}[1]"),
        ("GET pets (new)", "GET pets (new)[1]"),
        # Surefire 2
        ("GET pets {id}", "GET pets {id}{int}[1]"),
        ("many", "many{int}[2]"),
        ("many", "many{int[], String}[2]"),
        ("one", "one{TestInfo}"),
        ("made", "made{TestInfo}[1][1]"),
        # TestNG
        ("many", "many[1](a {b})"),
    ],
)
def test_a_name_with_brackets_is_found(tmp_path: Path, method: str, name: str) -> None:
    """Requirement: Kotlin, Groovy and Spock tests can have brackets in their name, as in GET pets {id}."""
    report = _report(tmp_path, [name])
    test = f"Api#{method}"
    assert report.red([test], JUnitIds()) == set()
    assert list(report.attempts([test], JUnitIds())) == [test]
    assert report.outside(["Api#other"], ["Api#other", test], JUnitIds()) == [test]


def test_no_name_is_lost_that_a_cut_at_the_first_bracket_finds() -> None:
    """Requirement: The search for longer names finds each test that the plain cut finds."""
    methods = ["get", "GET pets", "GET pets {id}", "GET pets (new)", "x{a}", "x(a)", "x[1]", "f {a} [b]"]
    types = ["", "()", "(int)", "(String[])", "(String[], int)", "(Map)"]
    rows = ["", "[2]", "[1][2]", "[1][2][3]", "[0: a]", "[a{b}(c)]", "[1](v)", "[1](v{x}[2])", "(1, 2) [0]", "[1] v"]
    known = {("Api", method) for method in methods}
    names = list(map("".join, itertools.product(methods, types, rows)))

    # Surefire 2 takes out () and changes every other round bracket.
    names += [name.replace("()", "").replace("(", "{").replace(")", "}") for name in names]
    cut = {name for name in names if ("Api", re.split(r"[(\[{]", name)[0]) in known}
    assert len(cut) > 100
    assert [name for name in cut if JUnitReport._method("Api", name, known) not in known] == []


def test_a_brace_in_a_name_does_not_make_it_another_test(tmp_path: Path) -> None:
    assert _report(tmp_path, ["pets{id}()"]).red(["Api#pets"], JUnitIds()) is None
