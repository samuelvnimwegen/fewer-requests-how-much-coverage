import json
import subprocess
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.php import PhpTests

CASES = """
<testcase classname="Tests.Api" name="testGet with data set #0"/>
<testcase classname="Tests.Api" name='testGet with data set "x(+)~a|b /#Q"'><failure/></testcase>
<testcase classname="Tests.Api" name="testAdd"><skipped/></testcase>
"""
IDS = ["Tests.Api#testGet with data set #0", 'Tests.Api#testGet with data set "x(+)~a|b /#Q"', "Tests.Api#testAdd"]


def test_phpunit_quotes_complete_names_including_provider_punctuation() -> None:
    assert PhpTests.pattern(IDS[1:]) == (
        r'~\A(?:Tests\\Api::testGet\ with\ data\ set\ "x\(\+\)\~a\|b\ /\#Q"|Tests\\Api::testAdd)\z~'
    )


@pytest.mark.parametrize("ids", [[], ["A"], ["A#"], ["#method"], ["A#test", "A#test"], ["A#foo\nbar"]])
def test_phpunit_rejects_bad_lists(ids: list[str]) -> None:
    with pytest.raises(ValueError):
        PhpTests.pattern(ids)


@pytest.mark.parametrize(
    ("cases", "code"),
    [
        ("", 0),
        (CASES, 0),
        (CASES, 127),
        (CASES + CASES, 1),
        ('<testcase name="test"/>', 0),
        ('<testcase classname="C" name="test"/>', 2),
        ('<testcase classname="C" name="test&#10;next"/>', 0),
    ],
)
def test_phpunit_rejects_ambiguous_or_incomplete_runs(tmp_path: Path, cases: str, code: int) -> None:
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuite>{cases}</testsuite>")
    with pytest.raises(ValueError):
        PhpTests.results(path, code)


def _phpunit(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
    report = Path(command[command.index("--log-junit") + 1])
    assert command[0] == "php" and command[-1] == "tests/Feature"
    report.write_text(f"<testsuites><testsuite>{CASES}</testsuite></testsuites>")
    if "-d" in command:
        assert Path(command[2].removeprefix("auto_prepend_file=")).is_file()
        folder = Path(env["LESSTESTS_PHP_RUN"])
        assert folder == report.parent
        methods = ["testGet", "testGet", env.get("LAST_METHOD", "testAdd")]
        windows = [
            {"method": "Tests\\Api::" + name, "start_ns": i * 10, "end_ns": i * 10 + 5}
            for i, name in enumerate(methods)
        ]
        (folder / "windows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in windows))
        if "NO_LISTENER" not in env:
            call = dict(method="GET", target="/pets", status=200, request_body="", answer_body="e30=")
            (folder / "exchanges.jsonl").write_text("".join(json.dumps(dict(call, ns=t)) + "\n" for t in (1, 8, 14)))
    else:
        assert "--filter" in command
    return subprocess.CompletedProcess(command, 1)


def test_phpunit_joins_same_method_by_data_set_and_reports_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", _phpunit)
    output = tmp_path / "run"
    assert PhpTests(["tests/Feature"]).record(output) == 1
    head, *calls = map(json.loads, (output / "suite.jsonl").read_text().splitlines())
    assert head["tests"] == IDS
    assert head["unowned"] == 1
    assert list(head["outcomes"].values()) == ["passed", "failed", "skipped"]
    assert [row["test"] for row in calls] == IDS[:2]
    with pytest.raises(FileExistsError):
        PhpTests([]).record(output)


@pytest.mark.parametrize("flag", ["LAST_METHOD", "NO_LISTENER"])
def test_phpunit_needs_both_matching_windows_and_a_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    monkeypatch.setattr(subprocess, "run", _phpunit)
    monkeypatch.setenv(flag, "other")
    with pytest.raises(ValueError):
        PhpTests(["tests/Feature"]).record(tmp_path / "run")
    assert not (tmp_path / "run/suite.jsonl").exists()


@pytest.mark.parametrize("ids", [IDS, IDS[::-1], IDS[:1], IDS + ["Tests.Api#missing"]])
def test_phpunit_publishes_only_exact_ordered_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ids: list[str]
) -> None:
    monkeypatch.setattr(subprocess, "run", _phpunit)
    path = tmp_path / "result.xml"
    runner = PhpTests(["tests/Feature"])
    if ids == IDS:
        assert runner.run(ids, path) == 1
        assert JUnitReport(path).red(ids, JUnitIds()) == set(IDS[1:])
    else:
        with pytest.raises(ValueError, match="order"):
            runner.run(ids, path)
        assert not path.exists()


def test_phpunit_reports_unanswered_calls_separately_from_responses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        result = _phpunit(command, env=env, check=check)
        path = Path(env["LESSTESTS_PHP_RUN"]) / "exchanges.jsonl"
        with path.open("a") as stream:
            stream.write(json.dumps({"ns": 21, "error": "No RequestHandled event"}) + "\n")
        return result

    monkeypatch.setattr(subprocess, "run", run)
    output = tmp_path / "run"
    assert PhpTests(["tests/Feature"]).record(output) == 1
    assert "1 with no answer" in capsys.readouterr().out
    assert len((output / "suite.jsonl").read_text().splitlines()) == 3
    assert len((output / "exchanges.jsonl").read_text().splitlines()) == 4
