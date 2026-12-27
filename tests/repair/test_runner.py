import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fake_runner import FAKE_RUNNER

from lesstests.repair.loop import OutOfRuns
from lesstests.repair.runner import CommandRunner, JUnitIds, JUnitReport, PytestIds


def _runner(tmp_path: Path, before: str | None = None, max_runs: int | None = None) -> CommandRunner:
    (tmp_path / "fake_runner.py").write_text(FAKE_RUNNER)
    command = f"{shlex.join([sys.executable, str(tmp_path / 'fake_runner.py')])} {{file}} {{report}}"
    return CommandRunner(command, tmp_path / "runs", PytestIds(), before, max_runs=max_runs)


def _gone(pid: int) -> bool:
    """Wait for a killed process to end. A kill is not instant, and a dead process stays listed until it is reaped."""
    for _ in range(1000):
        try:
            os.kill(pid, 0)
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except (ProcessLookupError, FileNotFoundError):
            return True
        time.sleep(0.005)
    return False


def _report(tmp_path: Path, body: str) -> JUnitReport:
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>")
    return JUnitReport(path)


def test_pytest_ids_match_functions_classes_and_parameters() -> None:
    """Requirement: A node id maps to the class name and name pytest writes into its report."""
    ids = PytestIds()
    assert ids.case("tests/a.py::test_z") == ("tests.a", "test_z")
    assert ids.case("tests/api/a.py::TestX::test_y") == ("tests.api.a.TestX", "test_y")
    assert ids.case("tests/a.py::test_p[x::y-1]") == ("tests.a", "test_p[x::y-1]")


def test_junit_ids_split_at_the_hash() -> None:
    """Requirement: A Maven style id maps to its class and method."""
    assert JUnitIds().case("org.x.PetTest#adds") == ("org.x.PetTest", "adds")


def test_a_report_gives_the_tests_that_did_not_pass(tmp_path: Path) -> None:
    """Requirement: A failure, an error and a skip are red, since every picked test passed in the full suite."""
    report = _report(
        tmp_path,
        '<testcase classname="tests.a.TestX" name="test_y"><failure/></testcase>'
        '<testcase classname="tests.a" name="test_z"/>'
        '<testcase classname="tests.a" name="test_s"><skipped/></testcase>'
        '<testcase classname="tests.a" name="test_e"/><testcase classname="tests.a" name="test_e"><error/></testcase>',
    )
    tests = ["tests/a.py::TestX::test_y", "tests/a.py::test_z", "tests/a.py::test_s", "tests/a.py::test_e"]
    assert report.red(tests, PytestIds()) == {"tests/a.py::TestX::test_y", "tests/a.py::test_s", "tests/a.py::test_e"}


def test_a_report_that_lacks_a_test_is_no_result(tmp_path: Path) -> None:
    """Requirement: A test that did not run must not count as green."""
    report = _report(tmp_path, '<testcase classname="tests.a" name="test_z"/>')
    assert report.red(["tests/a.py::test_z", "tests/a.py::test_gone"], PytestIds()) is None


def test_a_missing_or_broken_report_is_no_result(tmp_path: Path) -> None:
    """Requirement: A runner that crashed leaves no verdict."""
    assert JUnitReport(tmp_path / "none.xml").red([], PytestIds()) is None
    (tmp_path / "broken.xml").write_text("<testsuites>")
    assert JUnitReport(tmp_path / "broken.xml").red([], PytestIds()) is None


def test_the_runner_runs_the_list_in_order_and_reads_the_red_tests(tmp_path: Path) -> None:
    """Requirement: The command gets the list file and the report path, and a failing exit code is no error."""
    runner = _runner(tmp_path)
    assert runner(["t.py::needs_setup", "t.py::other"]) == {"t.py::needs_setup"}
    assert runner(["t.py::setup", "t.py::needs_setup"]) == set()
    assert (tmp_path / "runs" / "run-002" / "tests.txt").read_text() == "t.py::setup\nt.py::needs_setup\n"


def test_the_runner_can_pass_the_ids_on_the_command_line(tmp_path: Path) -> None:
    """Requirement: `{tests}` becomes the quoted ids, so an id with a space or a bracket stays one argument."""
    script = "import sys; from pathlib import Path; Path(sys.argv[1]).write_text(chr(10).join(sys.argv[2:]))"
    command = f"{shlex.join([sys.executable, '-c', script, str(tmp_path / 'seen.txt')])} {{tests}}"
    CommandRunner(command, tmp_path / "runs", PytestIds())(["t.py::a b", "t.py::c[$x]"])
    assert (tmp_path / "seen.txt").read_text() == "t.py::a b\nt.py::c[$x]"


def test_the_reset_command_runs_before_every_run(tmp_path: Path) -> None:
    """Requirement: Each run starts from a fresh server, so the reset comes first every time."""
    marker = tmp_path / "resets.txt"
    runner = _runner(tmp_path, before=f"echo reset >> {shlex.quote(str(marker))}")
    runner(["t.py::setup"])
    runner(["t.py::setup"])
    assert marker.read_text() == "reset\nreset\n"


def test_a_failing_reset_stops_everything(tmp_path: Path) -> None:
    """Requirement: Without a fresh server no later run can be trusted."""
    with pytest.raises(RuntimeError, match="reset command"):
        _runner(tmp_path, before="exit 3")(["t.py::setup"])


def test_a_run_past_its_time_is_no_result_and_leaves_no_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: A hanging run counts as no result, and the runner behind the shell is killed with it."""
    pid_file = tmp_path / "pid.txt"
    wait = subprocess.Popen.wait

    def wait_for_child(process: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if timeout is None:
            return wait(process)
        assert timeout == 0.5
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if pid_file.exists() and pid_file.read_text().strip():
                break
            time.sleep(0.005)
        return wait(process, timeout=0.01)

    monkeypatch.setattr(subprocess.Popen, "wait", wait_for_child)
    command = f"sleep 30 & echo $! > {shlex.quote(str(pid_file))}; wait"
    runner = CommandRunner(command, tmp_path / "runs", PytestIds(), timeout=0.5)
    assert runner(["t.py::setup"]) is None
    assert _gone(int(pid_file.read_text()))


def test_a_reset_past_its_time_stops_everything(tmp_path: Path) -> None:
    """Requirement: The time limit holds for the reset command too."""
    runner = _runner(tmp_path, before="sleep 30")
    runner.timeout = 0.01
    with pytest.raises(RuntimeError, match="reset command"):
        runner(["t.py::setup"])


def test_an_empty_list_starts_no_run(tmp_path: Path) -> None:
    """Requirement: A runner with no test id would run the whole suite, so nothing is started."""
    runner = _runner(tmp_path)
    assert runner([]) == set()
    assert (runner.runs, (tmp_path / "runs").exists()) == (0, False)


def test_a_test_id_that_holds_a_mark_is_not_filled_in(tmp_path: Path) -> None:
    """Requirement: The marks are filled in one pass, so `{report}` inside an id stays as it is."""
    script = "import sys; from pathlib import Path; Path(sys.argv[1]).write_text(chr(10).join(sys.argv[2:]))"
    command = f"{shlex.join([sys.executable, '-c', script, str(tmp_path / 'seen.txt')])} {{tests}}"
    CommandRunner(command, tmp_path / "runs", PytestIds())(["t.py::a[{report}]"])
    assert (tmp_path / "seen.txt").read_text() == "t.py::a[{report}]"


def test_the_run_limit_stops_new_runs(tmp_path: Path) -> None:
    """Requirement: After the set number of runs the next call raises and starts nothing."""
    runner = _runner(tmp_path, max_runs=1)
    runner(["t.py::setup"])
    with pytest.raises(OutOfRuns):
        runner(["t.py::setup"])
    assert runner.runs == 1


def test_junit_groups_cases_of_one_method_and_keeps_any_failure(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        '<testcase classname="Pets" name="many(int)[1]"><failure/></testcase>'
        '<testcase classname="Pets" name="many(int)[2]"/>'
        '<testcase classname="Pets" name="old{String, int}[1]"><failure/></testcase>'
        '<testcase classname="Pets" name="factory()[1]"/>'
        '<testcase classname="Pets" name="other[1](value)"><skipped/></testcase>'
        '<testcase classname="Pets" name="other[2](two)"/>'
        '<testcase classname="Pets$Group" name="first()"/>',
    )
    tests = ["Pets#many", "Pets#old", "Pets#factory", "Pets#other", "Pets$Group#first"]
    assert report.red(tests, JUnitIds()) == {"Pets#many", "Pets#old", "Pets#other"}
    assert report.red(["Pets#ot"], JUnitIds()) is None


def test_repair_reads_all_jvm_reports_and_never_uses_an_old_one(tmp_path: Path) -> None:
    command = (
        """echo '<testsuite><testcase classname="A" name="a"/></testsuite>' > {reports}/TEST-A.xml && """
        """echo '<testsuite><testcase classname="B" name="b"><failure/></testcase></testsuite>' >{reports}/TEST-B.xml"""
    )
    tests = ["A#a", "B#b"]
    folder = tmp_path / "two classes"
    assert CommandRunner(command, folder, JUnitIds())(tests) == {"B#b"}
    assert CommandRunner("true {reports}", folder, JUnitIds())(tests) is None


def test_jvm_report_with_a_failed_shared_fixture_cannot_be_green(tmp_path: Path) -> None:
    report = _report(
        tmp_path,
        '<testcase classname="Pets" name="getPet"/><testcase classname="Pets" name="tearDown"><error/></testcase>',
    )
    report.path.rename(tmp_path / "TEST-Pets.xml")
    assert JUnitReport(tmp_path).red(["Pets#getPet"], JUnitIds()) is None


def test_interrupt_stops_the_repair_process_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wait = subprocess.Popen.wait
    processes: list[subprocess.Popen[bytes]] = []

    def interrupt(process: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if not processes:
            processes.append(process)
            raise KeyboardInterrupt
        return wait(process, timeout=timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            CommandRunner("exec sleep 30", tmp_path, PytestIds())(["test.py::one"])
        assert processes[0].poll() is not None
    finally:
        processes[0].kill()
        processes[0].wait()


def test_repair_interrupt_gives_the_runner_time_to_clean_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("suite.py").write_text("""
import time
from pathlib import Path
try:
    Path("ready").touch()
    time.sleep(30)
except KeyboardInterrupt:
    Path("clean").touch()
""")
    wait = subprocess.Popen.wait

    def interrupt(process: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if not Path("sent").exists():
            deadline = time.monotonic() + 5
            while not Path("ready").exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            Path("sent").touch()
            raise KeyboardInterrupt
        return wait(process, timeout=timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupt)
    with pytest.raises(KeyboardInterrupt):
        CommandRunner(f'exec "{sys.executable}" suite.py', tmp_path, PytestIds())(["test.py::one"])
    assert Path("clean").exists()


@pytest.mark.parametrize("strict", [False, True])
def test_a_failed_command_with_an_all_passing_report_is_no_result(tmp_path: Path, strict: bool) -> None:
    runner = _runner(tmp_path)
    runner.strict = strict
    runner.command += " && exit 3"
    assert runner(["t.py::setup"]) is None


def test_a_coverage_limit_failure_explains_the_exit_and_names_the_log(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _runner(tmp_path)
    runner.command += " && echo 'Coverage below minimum' && exit 3"
    assert runner(["t.py::setup"]) is None
    message = capsys.readouterr().err
    log = tmp_path / "runs" / "run-001" / "output.txt"
    assert "code 3" in message and "all requested tests passed" in message
    assert str(log) in message and "coverage limit" in message
    assert "Coverage below minimum" in log.read_text()


def test_distinct_pytest_ids_must_not_share_one_xml_result(tmp_path: Path) -> None:
    report = _report(tmp_path, '<testcase classname="test_api.TestGroup" name="test_api"/>')
    tests = ["test_api.py::TestGroup::test_api", "test_api/TestGroup.py::test_api"]
    assert report.red(tests, PytestIds()) is None
    runner = _runner(tmp_path)
    with pytest.raises(ValueError) as error:
        runner(tests)
    assert runner.runs == 0
    assert all(test in str(error.value) for test in tests)


@pytest.mark.parametrize("outcome", ["error", "failure"])
@pytest.mark.parametrize("test, style", [("Pets#getPet", JUnitIds()), ("Pets.py::getPet", PytestIds())])
def test_one_xml_report_must_not_hide_a_failed_fixture(
    tmp_path: Path, test: str, style: JUnitIds | PytestIds, outcome: str
) -> None:
    report = _report(
        tmp_path,
        f'<testcase classname="Pets" name="getPet"/><testcase classname="Pets" name="tearDown"><{outcome}/></testcase>',
    )
    assert report.red([test], style) is None


@pytest.mark.skipif(os.name != "posix", reason="The limit for one argument is a Unix rule")
def test_a_list_longer_than_one_argument_still_runs_with_the_same_quotes(tmp_path: Path) -> None:
    tests = [f"t.py::test_{'long' * 20}[{i}-it's $HOME]" for i in range(2000)]
    runner = CommandRunner(
        "printf '%s\\n' {tests} > seen.txt; pwd > {report}", tmp_path / "runs", PytestIds(), cwd=tmp_path
    )
    assert runner(tests) is None
    assert (tmp_path / "seen.txt").read_text().splitlines() == tests
    assert (tmp_path / "runs" / "run-001" / "report.xml").read_text().strip() == str(tmp_path.resolve())


def test_dropped_tests_that_ran_are_named_but_skipped_and_shared_names_are_not(tmp_path: Path) -> None:
    """Requirement: Only a test that surely ran outside the list counts. Some runners report the rest as skipped."""
    report = _report(
        tmp_path,
        '<testcase classname="Pets" name="add"/>'
        '<testcase classname="Pets" name="add (twice)"/>'
        '<testcase classname="Pets" name="rows[2]"><failure/></testcase>'
        '<testcase classname="Pets" name="left"><skipped/></testcase>'
        '<testcase classname="Pets" name="unknown"/>',
    )
    order = ["Pets#add", "Pets#add (twice)", "Pets#rows", "Pets#left", "Pets#gone"]
    assert report.outside(["Pets#add"], order, JUnitIds()) == ["Pets#add (twice)", "Pets#rows"]
    assert report.outside(["Pets#add", "Pets#add (twice)", "Pets#rows"], order, JUnitIds()) == []
    twins = ["Pets.py::T::add", "Pets/T.py::add"]
    (tmp_path / "report.xml").write_text('<testsuite><testcase classname="Pets.T" name="add"/></testsuite>')
    assert report.outside(twins[:1], twins, PytestIds()) == []
    (tmp_path / "report.xml").write_text("<testsuite><testcase")
    assert report.outside(["Pets#add"], order, JUnitIds()) == []
