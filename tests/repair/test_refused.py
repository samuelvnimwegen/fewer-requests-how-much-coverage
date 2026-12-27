"""A run that cannot be used says nothing about a missing test, so repair must not search after it."""

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from fake_runner import FAKE_RUNNER

from lesstests import cli
from lesstests.repair.runner import REFUSED, CommandRunner, JUnitIds, PytestIds, RunStoppedError, refuse
from lesstests.repair.study import AloneStudy, RepairReport, Scope
from lesstests.suite.elixir import PhoenixTests
from lesstests.suite.go import GoTests
from lesstests.suite.php import PhpTests
from lesstests.suite.ruby import RailsTests
from lesstests.suite.runners import MarkedRunner
from lesstests.suite.rust import RustTests
from lesstests.suite.watch import MARKS, Watch

ORDER = [f"t.py::a{number}" for number in range(6)] + ["t.py::setup", "t.py::kept"]
RUN = f"{sys.executable} {{script}} {{{{file}}}} {{{{report}}}}"
# A short list fails as with a coverage limit. The whole list passes, so a search would find a way out.
LIMIT = "\nif len(tests) < 5: print('Coverage is 41%'); sys.exit(1)\n"


def _repair(folder: Path, command: str, *options: str) -> None:
    (folder / "order").write_text("\n".join(ORDER))
    (folder / "kept").write_text("t.py::kept\n")
    lists = ["--order", str(folder / "order"), "--kept", str(folder / "kept")]
    cli.main(["repair", *lists, "--out", str(folder / "out"), "--run", command, *options])


def _script(folder: Path, before: str = "", after: str = "") -> str:
    head = "import os, sys\nfrom pathlib import Path\ntests = Path(sys.argv[1]).read_text().split()\n"
    tail = FAKE_RUNNER.replace('sys.exit(1 if "<failure/>" in "".join(cases) else 0)', "")
    (folder / "run.py").write_text(head + before + tail + after)
    return RUN.format(script=folder / "run.py")


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        (f"if len(tests) < 5: print('x.py: error: Tests overlap.'); sys.exit({REFUSED})\n", "", "Tests overlap"),
        ("if len(tests) < 5: sys.exit(4)\n", "", "command line usage error"),
        ("", LIMIT, "code 1 although all requested tests passed"),
    ],
)
def test_a_run_that_cannot_be_used_stops_repair_after_one_repeat(
    tmp_path: Path, before: str, after: str, reason: str
) -> None:
    """Requirement: No test comes back because of a run that says nothing about the tests."""
    with pytest.raises(SystemExit, match=reason) as stopped:
        _repair(tmp_path, _script(tmp_path, before, after))
    out = tmp_path / "out"
    assert str(out / "runs/run-002/output.txt") in str(stopped.value)
    assert len(list((out / "runs").iterdir())) == 2
    assert not (out / "repaired.txt").exists()


def test_a_command_that_does_not_exist_stops_repair(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no-such-runner.*not found"):
        _repair(tmp_path, "no-such-runner {file} {report}")
    assert len(list((tmp_path / "out/runs").iterdir())) == 2


@pytest.mark.parametrize(
    ("before", "after", "code", "reason"),
    [
        (f"print('x.py: error: Tests overlap.'); sys.exit({REFUSED})", "", REFUSED, "x.py: error: Tests overlap."),
        ("sys.exit(4)", "", 4, "Pytest exited with code 4 (command line usage error)."),
        (
            "",
            "sys.exit(3)",
            3,
            "The command ended with code 3 although all requested tests passed. "
            "If a coverage limit caused this, turn it off for this command.",
        ),
    ],
)
def test_one_refused_run_can_be_bad_luck(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], before: str, after: str, code: int, reason: str
) -> None:
    """Requirement: The list can be fine, but nobody may think that every run was green."""
    flag = f"\nflag = Path({str(tmp_path / 'flag')!r})\n"
    first = f"{flag}if not flag.exists(): flag.touch(); "
    _repair(tmp_path, _script(tmp_path, before and f"{first}{before}\n", after and f"{first}{after}\n"))
    output, errors = capsys.readouterr()
    line = f"Run 1 did not count, exit code {code}. {reason} See {tmp_path / 'out/runs/run-001/output.txt'}."
    assert errors.splitlines() == [line]
    assert "The repaired list has 1 tests and is green in 2 of 3 runs, 1 run did not count." in output
    summary = json.loads((tmp_path / "out/repair.json").read_text())
    assert (summary["green"], summary["final_runs"], summary["final_runs_not_counted"]) == (True, [[], []], [line])
    assert (tmp_path / "out/repaired.txt").read_text() == "t.py::kept\n"


def test_a_refused_run_of_an_earlier_list_does_not_count_for_the_final_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: The verdict is about the runs of the repaired list only."""
    once = f"flag = Path({str(tmp_path / 'flag')!r})\nif not flag.exists(): flag.touch(); sys.exit({REFUSED})\n"
    _repair(tmp_path, _script(tmp_path, once + "if 't.py::setup' not in tests: os._exit(1)\n"))
    output, errors = capsys.readouterr()
    assert errors.count("Run 1 did not count") == 1
    assert "The repaired list has 2 tests and is green in every run." in output
    assert json.loads((tmp_path / "out/repair.json").read_text())["final_runs_not_counted"] == []


def test_a_second_refused_run_is_only_in_the_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="Tests overlap"):
        _repair(tmp_path, _script(tmp_path, f"print('Tests overlap.'); sys.exit({REFUSED})\n"))
    assert capsys.readouterr().err.count("did not count") == 1


@pytest.mark.parametrize(
    ("first", "reason"),
    [
        ("exit 1", "The build ended before any test ran."),
        ("{write}; exit 1", "The build failed outside the tests or ran tests that are not in the list."),
    ],
)
def test_a_jvm_build_that_fails_once_shows_in_the_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], first: str, reason: str
) -> None:
    """Requirement: A build that sometimes fails after its tests never stays hidden."""
    row = json.dumps({"test": "A#a", "outcome": "passed", "start_ns": 1, "end_ns": 2})
    write = f"echo '{row}' > {{reports}}/{MARKS}"
    flag = shlex.quote(str(tmp_path / "flag"))
    command = f"[ -e {flag} ] || {{{{ touch {flag}; {first.format(write=write)}; }}}}; {write}"
    runner = MarkedRunner(command.replace("{{", "{").replace("}}", "}"), tmp_path / "runs", JUnitIds())
    study = AloneStudy(["A#a"], ["A#a"], Scope(), runner.trial, not_counted=runner.not_counted)
    verdict = RepairReport(study.repair(tmp_path / "out")).markdown()
    assert "green in 2 of 3 runs, 1 run did not count." in verdict
    line = f"Run 1 did not count, exit code 1. {reason} See {tmp_path / 'runs/run-001/output.txt'}."
    assert capsys.readouterr().err.splitlines() == [line]


def test_the_run_limit_also_counts_the_repeat(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="usable report"):
        _repair(tmp_path, _script(tmp_path, f"sys.exit({REFUSED})\n"), "--repeats", "1", "--max-runs", "1")
    assert len(list((tmp_path / "out/runs").iterdir())) == 1


def test_a_crash_still_brings_the_missing_test_back(tmp_path: Path) -> None:
    """Requirement: A test can end the process because an earlier test is missing."""
    _repair(tmp_path, _script(tmp_path, "if 't.py::setup' not in tests: os._exit(1)\n"))
    assert (tmp_path / "out/repaired.txt").read_text().splitlines() == ORDER[-2:]


def test_a_refused_part_of_a_search_is_only_a_failed_trial(tmp_path: Path) -> None:
    """Requirement: One list that the wrapper refuses must not end a repair that can use other lists."""
    refused = f"if 't.py::a1' in tests and len(tests) < 8: sys.exit({REFUSED})\n"
    _repair(tmp_path, _script(tmp_path, refused + "if 't.py::setup' not in tests: os._exit(1)\n"))
    assert (tmp_path / "out/repaired.txt").read_text().splitlines() == ORDER[-2:]


def test_a_coverage_limit_also_stops_the_repair_of_a_red_test(tmp_path: Path) -> None:
    """Requirement: Tests that only lift the coverage never come back, also not next to a needed test."""
    red = "if name == 'kept' and 't.py::setup' not in tests: red = True\n    cases.append"
    command = _script(tmp_path, "", LIMIT)
    script = tmp_path / "run.py"
    script.write_text(script.read_text().replace("cases.append", red))
    with pytest.raises(SystemExit, match="all requested tests passed"):
        _repair(tmp_path, command)
    assert not (tmp_path / "out/repaired.txt").exists()


def test_only_a_repair_run_of_a_wrapper_has_the_exit_code_for_a_refusal(capsys: pytest.CaptureFixture[str]) -> None:
    parser = argparse.ArgumentParser(prog="go.py")
    for error, repair, code in [
        (ValueError("Overlap."), True, REFUSED),
        (RunStoppedError("Overlap."), True, 2),
        (ValueError("Overlap."), False, 2),
    ]:
        with pytest.raises(SystemExit) as stopped:
            refuse(parser, error, repair)
        assert stopped.value.code == code
        assert capsys.readouterr().err.endswith("go.py: error: Overlap.\n")


@pytest.mark.parametrize(
    ("module", "test", "options"),
    [
        ("elixir", "a_test.exs:3#A.test a", []),
        ("ruby", "A#test_a", ["a_test.rb"]),
        ("php", "A#a", []),
        ("go", "go#TestA", []),
        ("dotnet", "A#a", []),
        ("rust", "rust#a", ["--lib"]),
        ("behave", "behave#a", ["--", "features"]),
        ("robot", "robot#a", ["--", "tests"]),
    ],
)
def test_every_wrapper_says_that_it_refused_a_list(tmp_path: Path, module: str, test: str, options: list[str]) -> None:
    """Requirement: A list with the same test twice, or a missing runner, can never be a missing test."""
    (tmp_path / "list").write_text(f"{test}\n{test}\n")
    lists = ["--file", "list", "--report", "report.xml"]
    done = subprocess.run(
        [sys.executable, "-m", f"lesstests.suite.{module}", *lists, *options],
        cwd=tmp_path,
        env={"PATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == REFUSED, done.stderr
    assert f"{module}.py: error: " in done.stderr.splitlines()[-1]


def test_wrappers_tell_a_runner_that_ended_early_from_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "events").write_text('["owner", "a"]\n')
    with pytest.raises(RunStoppedError):
        PhoenixTests.read(tmp_path / "events", 1)
    with pytest.raises(RunStoppedError):
        PhpTests.results(tmp_path / "missing.xml", 255)
    with pytest.raises(RunStoppedError):
        RustTests.outcome("a", "running 1 test\n", 134)
    with pytest.raises(RunStoppedError):
        GoTests(["go#TestA", "go#TestB"]).report(['{"Action": "run", "Test": "TestA"}'], 1, tmp_path / "report.xml")
    monkeypatch.setattr(RailsTests, "_invoke", lambda *args: 1)
    with pytest.raises(RunStoppedError):
        RailsTests("minitest", []).run(["A#test_a"], tmp_path / "report.xml")


@pytest.mark.parametrize(
    ("marks", "code", "reason"),
    [
        (None, 1, "before any test"),
        ("ab", 1, "outside the tests"),
        ("abc", 0, "outside the tests"),
        ("a", 1, ""),
        ("a", 137, ""),
    ],
)
def test_a_jvm_build_that_fails_outside_the_tests_is_refused(
    tmp_path: Path, marks: str | None, code: int, reason: str
) -> None:
    if marks is not None:
        rows = [f'{{"test":"A#{t}","outcome":"passed","start_ns":{i},"end_ns":{i}}}\n' for i, t in enumerate(marks)]
        (tmp_path / MARKS).write_text("".join(rows))
    runner = MarkedRunner("", tmp_path, JUnitIds())
    assert runner.result(tmp_path, ["A#a", "A#b"], code) is None
    assert reason in runner.refused and bool(reason) == bool(runner.refused)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
@pytest.mark.parametrize(
    ("body", "code"),
    [("process.on('exit', () => { process.exitCode = 1; });", REFUSED), ("test('b', () => process.exit(1));", 1)],
)
def test_the_node_helper_tells_a_refusal_from_a_test_that_ends_the_process(
    tmp_path: Path, body: str, code: int
) -> None:
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "a.test.js").write_text(f"const test = require('node:test');\ntest('a', () => {{}});\n{body}\n")
    (tmp_path / "list").write_text("node#a.test.js/a@1\n" + "node#a.test.js/b@1\n" * (code == 1))
    command = ["node", str(Watch.plugin_folder() / "run.cjs"), "node", "--file", "list", "--report", "report.xml"]
    done = subprocess.run([*command, "--", "a.test.js"], cwd=tmp_path, capture_output=True, text=True)
    assert done.returncode == code, done.stdout + done.stderr
    assert not (tmp_path / "report.xml").exists()
    if code == REFUSED:
        assert done.stderr.splitlines()[-1] == "Error: The runner failed outside a test."


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_a_runner_that_dies_while_it_writes_a_mark_is_no_refusal(tmp_path: Path) -> None:
    jest = tmp_path / "node_modules/jest/bin/jest.js"
    jest.parent.mkdir(parents=True)
    jest.write_text(
        "require('node:fs').appendFileSync(process.env.LESSTESTS_MARKS, '{\"test\": \"je'); process.exit(1);"
    )
    (tmp_path / "list").write_text("jest#a.js/a@1\n")
    command = ["node", str(Watch.plugin_folder() / "run.cjs"), "jest", "--file", "list", "--report", "report.xml"]
    assert subprocess.run(command, cwd=tmp_path, capture_output=True).returncode == 1


def test_a_reason_hides_credentials(tmp_path: Path) -> None:
    runner = CommandRunner(f"echo 'Bad call /a?password=secret1'; exit {REFUSED}", tmp_path, PytestIds())
    assert runner(["t.py::a"]) is None
    assert "Bad call" in runner.refused and "secret1" not in runner.refused


def test_a_failed_test_is_never_a_refusal(tmp_path: Path) -> None:
    report = tmp_path / "report.xml"
    case = ET.fromstring('<testsuite><testcase classname="t" name="a"><failure/></testcase></testsuite>')
    ET.ElementTree(case).write(report)
    runner = CommandRunner("", tmp_path, PytestIds())
    assert runner.result(report, ["t.py::a"], REFUSED) == {"t.py::a"}
    assert not runner.refused
