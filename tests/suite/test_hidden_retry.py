"""A retry must not hide that a kept test needs a dropped one."""

import json
import shlex
import shutil
import socket
import sys
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.repair.runner import CommandRunner, JUnitIds, JUnitReport
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.runners import MarkedRunner, PytestSuite
from lesstests.suite.watch import SuiteJoin

# The same hooks and reports as pytest-rerunfailures with --reruns 1.
RERUN = """
from _pytest.runner import runtestprotocol

def pytest_report_teststatus(report):
    if report.outcome == "rerun":
        return "rerun", "R", "RERUN"

def pytest_runtest_protocol(item, nextitem):
    for last in (False, True):
        item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
        item._initrequest()
        reports = runtestprotocol(item, nextitem=nextitem, log=False)
        again = not last and any(report.failed for report in reports)
        for report in reports:
            if again and report.failed:
                report.outcome = "rerun"
            item.ihook.pytest_runtest_logreport(report=report)
        item.ihook.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
        if not again:
            return True
"""
FLAKY = """

tries = []

def test_flaky():
    tries.append(1)
    connection = HTTPConnection("127.0.0.1", int(os.environ["API_PORT"]))
    connection.request("GET", "/other")
    connection.getresponse().read()
    connection.close()
    assert len(tries) > 1
"""


@pytest.fixture
def auto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COUNTER_PORT", port)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    shutil.copy(Path(__file__).parents[2] / "examples/test_counter.py", "test_counter.py")
    Path("conftest.py").write_text(RERUN)
    return ["auto", "--upstream", port, "--out", "run", "--repair", "--", sys.executable, "-m", "pytest", "-q"]


def test_a_kept_test_that_passes_only_on_a_retry_gets_its_setup_back(
    auto: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: Alone, the first try leaves the counter at one and the second then passes without the setup."""
    cli.main([*auto, "test_counter.py"])
    result = json.loads(Path("run/checked/repair.json").read_text())
    assert result["red_alone"] == ["test_counter.py::test_second_increment"]
    assert result["green"]
    assert "test_counter.py::test_increment" in Path("run/checked/repaired.txt").read_text()
    text = capsys.readouterr()
    assert text.err.count("test_counter.py::test_second_increment passed only after a retry") == 1
    assert SuiteRecording.load(Path("run/suite.jsonl")).retried == []
    assert "retried" not in Path("run/suite.jsonl").read_text()


def test_a_test_that_also_needed_a_retry_in_the_recording_stays_green(
    auto: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with Path("test_counter.py").open("a") as file:
        file.write(FLAKY)
    cli.main([*auto, "test_counter.py"])
    result = json.loads(Path("run/checked/repair.json").read_text())
    assert result["green"] and result["red_alone"] == ["test_counter.py::test_second_increment"]
    assert SuiteRecording.load(Path("run/suite.jsonl")).retried == ["test_counter.py::test_flaky"]
    assert json.loads(Path("run/pick/reduction.json").read_text())["retried"] == ["test_counter.py::test_flaky"]
    assert capsys.readouterr().err.count("test_counter.py::test_flaky needed a retry") == 1


def test_auto_stops_at_a_check_that_cannot_be_used(auto: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: A coverage limit that only the picked list misses brings no test back."""
    Path("conftest.py").write_text("""
def pytest_sessionfinish(session):
    if session.config.option.xmlpath:
        session.exitstatus = 1
""")
    with pytest.raises(SystemExit, match=r"all requested tests passed.* See run/checked/runs/run-002/output\.txt"):
        cli.main([*auto, "test_counter.py", "-k", "not second"])
    assert "all requested tests passed" in capsys.readouterr().err
    assert len(list(Path("run/checked/runs").iterdir())) == 2
    assert not Path("run/checked/repaired.txt").exists()


CASE = '<testcase classname="A" name="a">{}</testcase>'


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize(
    "cases",
    [
        CASE.format("<flakyFailure/>"),
        CASE.format("<failure/>") + CASE.format(""),
        CASE.format("<skipped/>") + CASE.format(""),
    ],
    ids=["surefire", "gradle", "testng"],
)
def test_a_jvm_retry_is_red_unless_the_full_run_needed_one_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], cases: str, known: bool
) -> None:
    xml = shlex.quote(f"<testsuite>{cases}</testsuite>")
    runner = CommandRunner(f"echo {xml} > {{reports}}/TEST-A.xml", tmp_path, JUnitIds(), retried=["A#a"] * known)
    assert runner(["A#a"]) == (set() if known else {"A#a"})
    assert ("needed a retry" if known else "passed only after a retry") in capsys.readouterr().err


ROW = '<testcase classname="A" name="a(int)[{}]">{}</testcase>'
ONE, TWO = ROW.format(1, ""), ROW.format(2, "")


@pytest.mark.parametrize("needed", [False, True])
@pytest.mark.parametrize(
    "cases",
    [ONE + ROW.format(2, "<flakyFailure/>"), ONE + ROW.format(2, "<failure/>") + TWO],
    ids=["surefire", "gradle"],
)
def test_a_row_that_passes_only_on_a_retry_is_red_unless_the_full_run_needed_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], cases: str, needed: bool
) -> None:
    """Requirement: Rows in the marks of the full run are no retries and must not excuse one in repair."""
    monkeypatch.chdir(tmp_path)
    first = {"test": "A#a", "start_ns": 1, "end_ns": 9, "row": "m", "rows": [["1", 3], ["2", 6]]}
    again = {"test": "A#a", "start_ns": 11, "end_ns": 19, "row": "m", "rows": [["2", 16]], "outcome": "passed"}
    marks = [first | {"outcome": "failed"}, again] if needed else [first | {"outcome": "passed"}]
    Path("marks.jsonl").write_text("".join(json.dumps(mark) + "\n" for mark in marks))
    call = {"method": "GET", "target": "/pets", "status": 200, "request_body": "", "answer_body": ""}
    calls = [call | {"ns": ns} for ns in ((2, 5, 15) if needed else (2, 5))]
    Path("exchanges.jsonl").write_text("".join(json.dumps(row) + "\n" for row in calls))
    cli.main(["join", "--run", "."])
    cli.main(["reduce", "--recording", "suite.jsonl", "--out", "pick"])
    assert json.loads(Path("pick/reduction.json").read_text()).get("retried", []) == ["A#a"] * needed
    command = f": {{tests}}; echo {shlex.quote(f'<testsuite>{cases}</testsuite>')} > {{reports}}/TEST-A.xml"
    repair = ["repair", "--order", "pick/order.txt", "--kept", "pick/cover.txt", "--out", "checked", "--ids", "junit"]
    repair += ["--run", command]
    if needed:
        cli.main(repair)
    else:
        with pytest.raises(SystemExit) as stopped:
            cli.main(repair)
        assert stopped.value.code == 1
    assert json.loads(Path("checked/repair.json").read_text())["green"] is needed
    assert ("needed a retry" if needed else "passed only after a retry") in capsys.readouterr().err

    # `auto` reads the marks of the listener instead of the reports.
    Path("marks.jsonl").write_text("".join(json.dumps(mark) + "\n" for mark in (first | {"outcome": "failed"}, again)))
    runner = MarkedRunner("", tmp_path, JUnitIds(), retried=["A#a"] * needed)
    assert runner.result(tmp_path, ["A#a"], 0) == (set() if needed else {"A#a"})


def test_rows_with_one_name_are_no_retry(tmp_path: Path) -> None:
    """Requirement: The Gradle script gives all rows of a Spock feature one name."""
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuite>{CASE.format('') * 3}</testsuite>")
    assert JUnitReport(path).retried(["A#a"], JUnitIds()) == []
    runner = CommandRunner("exit 1", tmp_path, JUnitIds(), retried=["A#a"])
    path.write_text(f"<testsuite>{CASE.format('<failure/>')}{CASE.format('')}</testsuite>")
    assert runner.result(path, ["A#a"], 1) == {"A#a"}


def _marks(path: Path, *rows: tuple[str, str, str]) -> None:
    with path.open("w") as file:
        for number, (test, row, outcome) in enumerate(rows):
            print(json.dumps(dict(test=test, row=row, start_ns=number, end_ns=number, outcome=outcome)), file=file)


@pytest.mark.parametrize("known", [False, True])
@pytest.mark.parametrize("rows", [("4-2", "4-2"), ("retry", "data")])
def test_the_listener_marks_show_a_retry_too(tmp_path: Path, rows: tuple[str, str], known: bool) -> None:
    _marks(tmp_path / "marks.jsonl", ("A#a", rows[0], "failed"), ("A#a", rows[1], "passed"), ("B#b", "data", "passed"))
    assert SuiteJoin.read(tmp_path / "marks.jsonl").again == ["A#a"]
    runner = MarkedRunner("", tmp_path, JUnitIds(), retried=["A#a"] * known)
    assert runner.result(tmp_path, ["A#a", "B#b"], 0) == (set() if known else {"A#a"})


def test_another_order_than_the_list_gets_one_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    xml = '<testsuite><testcase classname="A" name="b"/><testcase classname="A" name="a"/></testsuite>'
    runner = CommandRunner(f"echo {shlex.quote(xml)} > {{report}}", tmp_path, JUnitIds())
    assert runner(["A#a", "A#b"]) == set() == runner(["A#a", "A#b"])
    assert capsys.readouterr().err.count("another order") == 1
    assert runner(["A#b", "A#a"]) == set()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("setting", "option"), [("", "-p no:randomly"), ("--randomly-seed=1", "--randomly-dont-reorganize")]
)
def test_the_pytest_check_keeps_the_order_of_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str, option: str
) -> None:
    """Requirement: Without the plugin its options are unknown, so a project that sets one keeps the plugin."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    Path("api").mkdir()
    Path("api/pytest.ini").write_text(f"[pytest]\naddopts = {setting}\n")
    suite = PytestSuite(["pytest", "api"])
    assert suite.default_repair(tmp_path) == f"pytest {option} {{tests}} --junitxml={{report}}"


def test_a_repair_without_a_reset_says_where_the_checks_began(
    auto: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main([*auto, "test_counter.py"])
    line = "No --before command"
    assert capsys.readouterr().out.count(line) == 1
    pick = ["--order", "run/pick/order.txt", "--kept", "run/checked/repaired.txt"]
    command = shlex.quote(sys.executable) + " -m pytest -q {tests} --junitxml={report}"
    cli.main(["repair", *pick, "--out", "again", "--run", command])
    assert capsys.readouterr().out.count(line) == 1
    cli.main(["repair", *pick, "--out", "again", "--run", command, "--before", "true"])
    assert line not in capsys.readouterr().out
