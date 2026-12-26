import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from lesstests.suite.dotnet import Dotnet
from lesstests.suite.watch import SuiteJoin


def _results(tmp_path: Path, second: str = "Passed") -> Path:
    path = tmp_path / "results.trx"
    path.write_text(f"""<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
<TestDefinitions>
 <UnitTest id="a"><TestMethod className="App.Tests" name="List" /></UnitTest>
 <UnitTest id="b"><TestMethod className="App.Tests" name="List" /></UnitTest>
</TestDefinitions>
<Results>
 <UnitTestResult testId="a" outcome="Passed" />
 <UnitTestResult testId="b" outcome="{second}" />
</Results></TestRun>""")
    return path


def _events(tmp_path: Path) -> Path:
    path = tmp_path / "events"
    path.write_text(
        '{"start":"App.Tests#List","ns":1}\n'
        '{"ns":2,"method":"GET","target":"/p","status":200,"request_body":"","answer_body":"YWJj"}\n'
        '{"end":"App.Tests#List","ns":3}\n'
        '{"start":"App.Tests#List","ns":4}\n'
        '{"end":"App.Tests#List","ns":5}\n'
    )
    return path


def test_theory_rows_share_the_worst_outcome_and_keep_their_own_windows(tmp_path: Path) -> None:
    result = Dotnet(_events(tmp_path), _results(tmp_path, "Failed"), 1)
    result.save(tmp_path / "run")
    marks = tmp_path / "run/marks.jsonl"
    assert [json.loads(row)["outcome"] for row in marks.read_text().splitlines()] == ["failed", "failed"]
    recording = SuiteJoin.read(marks).run_folder(marks.parent)
    assert recording.tests == ["App.Tests#List"]
    assert recording.calls[0].answer_body == b"abc"
    assert not recording.passed("App.Tests#List")
    report = tmp_path / "report.xml"
    result.report(["App.Tests#List"], report)
    assert ET.parse(report).find("testcase/failure") is not None


def test_dotnet_refuses_overlapping_windows_and_missing_rows(tmp_path: Path) -> None:
    events, trx = _events(tmp_path), _results(tmp_path)
    rows = events.read_text().splitlines(keepends=True)
    for partial in (rows[:3], [rows[0], rows[3], *rows[1:3], rows[4]], rows[:-1], [*rows, rows[1]]):
        events.write_text("".join(partial))
        with pytest.raises(ValueError):
            Dotnet(events, trx, 0)


def test_dotnet_refuses_a_bad_exit_or_a_different_pick(tmp_path: Path) -> None:
    events, trx = _events(tmp_path), _results(tmp_path)
    with pytest.raises(ValueError):
        Dotnet(events, trx, 1)
    result = Dotnet(events, trx, 0)
    with pytest.raises(ValueError):
        result.report(["App.Tests#Other"], tmp_path / "report.xml")
    assert not (tmp_path / "report.xml").exists()


def test_installer_leaves_an_existing_hook_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from lesstests.suite.dotnet import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["dotnet", "--install"])
    main()
    hook = tmp_path / "LessTests.cs"
    assert "DisableTestParallelization = true" in hook.read_text()
    hook.write_text("local edits")
    with pytest.raises(SystemExit):
        main()
    assert hook.read_text() == "local edits"


def test_dotnet_rejects_a_capture_error_even_if_all_the_tests_passed(tmp_path: Path) -> None:
    events = _events(tmp_path)
    with events.open("a") as file:
        file.write('{"error":"Overlapping xUnit tests."}\n')
    with pytest.raises(ValueError, match="Overlapping"):
        Dotnet(events, _results(tmp_path), 0)


def test_existing_recording_is_refused_before_running_tests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from lesstests.suite.dotnet import main

    monkeypatch.setattr(sys, "argv", ["dotnet", "--record", str(tmp_path)])
    with pytest.raises(SystemExit):
        main()
