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


def test_a_retried_test_is_named_in_the_refusal(tmp_path: Path) -> None:
    """Requirement: NUnit and MSTest report a retried test once, but the hook marks every attempt."""
    trx = _results(tmp_path)
    tree = ET.parse(trx)
    results = tree.getroot()[1]
    results.remove(results[1])
    tree.write(trx)
    with pytest.raises(ValueError, match="App.Tests#List ran more than once. Turn retries off"):
        Dotnet(_events(tmp_path), trx, 0, "nunit")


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


@pytest.mark.parametrize("args", [["--install"], ["--record", "run"], ["--file", "pick", "--report", "report.xml"]])
def test_a_project_on_the_new_test_platform_stops_with_the_way_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    import subprocess
    import sys

    from lesstests.suite.dotnet import main

    def run(*_: object, **__: object) -> None:
        raise AssertionError("dotnet ran")

    project = tmp_path / "tests/Pets"
    project.mkdir(parents=True)
    (tmp_path / "global.json").write_text(
        '{\n  // see https://aka.ms/dotnet\n  "test": { "runner": "Microsoft.Testing.Platform" }\n}\n'
    )
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", ["dotnet", *args])
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(SystemExit) as error:
        main()
    message = capsys.readouterr().err
    assert error.value.code == (78 if "--file" in args else 2) and str(tmp_path / "global.json") in message
    assert "Microsoft.Testing.Platform" in message and "needs VSTest" in message
    assert not list(project.iterdir())


@pytest.mark.parametrize(
    "near", ['{"test": {"runner": "VSTest"}}', '{\n // "runner": "Microsoft.Testing.Platform"\n}', None]
)
def test_the_nearest_global_json_decides_the_test_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, near: str | None
) -> None:
    import sys

    from lesstests.suite.dotnet import main

    project = tmp_path / "Pets"
    project.mkdir()
    if near:
        (tmp_path / "global.json").write_text('{"test": {"runner": "Microsoft.Testing.Platform"}}')
        (project / "global.json").write_text(near)
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", ["dotnet", "--install"])
    main()
    assert (project / "LessTests.cs").is_file()


@pytest.mark.parametrize(("marks", "missing"), [(True, "No VSTest results"), (False, "No test marks")])
def test_missing_evidence_names_the_test_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], marks: bool, missing: str
) -> None:
    import subprocess
    import sys

    from lesstests.suite.dotnet import main

    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        if marks:
            _events(Path(env["LESSTESTS_DOTNET"]).parent)
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["dotnet", "--record", "run"])
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(SystemExit):
        main()
    message = capsys.readouterr().err
    assert missing in message and "Microsoft.Testing.Platform" in message
    assert not Path("run").exists()


def test_the_hook_takes_the_handlers_that_the_guide_passes() -> None:
    root = Path(__file__).parents[2]
    assert "MarkAttribute.Client(factory, new AuthHandler())" in (root / "docs/dotnet.md").read_text(encoding="utf-8")
    hook = (root / "src/lesstests/suite/plugin/LessTests.cs").read_text(encoding="utf-8")
    assert "Client<T>(WebApplicationFactory<T> factory, params DelegatingHandler[] own)" in hook
    # The recorder comes last, so it sees the request after the login handler changed it.
    assert "[.. own, new Recorder()]" in hook


def test_the_hook_compiles_on_dotnet_8_and_with_older_xunit_3() -> None:
    """Requirement: System.Threading.Lock needs .NET 9 and the Parallelization attribute needs xUnit v3 4.0."""
    root = Path(__file__).parents[2]
    hook = (root / "src/lesstests/suite/plugin/LessTests.cs").read_text(encoding="utf-8")
    assert "Lock Gate" not in hook
    old = hook.partition("#if XUNIT_V3 && !XUNIT_V3_BEFORE_4\n")[2].partition("#endif")[0].partition("#else")
    assert "Parallelization(" in old[0] and "CollectionBehavior(DisableTestParallelization = true)" in old[2]
    assert "#define XUNIT_V3_BEFORE_4" in (root / "docs/dotnet.md").read_text(encoding="utf-8")


def test_dotnet_rejects_a_capture_error_even_if_all_the_tests_passed(tmp_path: Path) -> None:
    events = _events(tmp_path)
    with events.open("a") as file:
        file.write('{"error":"Overlapping xUnit tests."}\n')
    with pytest.raises(ValueError, match="Overlapping"):
        Dotnet(events, _results(tmp_path), 0)


def test_a_caught_call_error_keeps_its_test_and_the_other_calls(tmp_path: Path) -> None:
    events = _events(tmp_path)
    rows = events.read_text().splitlines(keepends=True)
    rows.insert(4, '{"ns":5,"method":"POST","target":"/q","request_body":"YWJj","error":"No HTTP response"}\n')
    events.write_text("".join(rows).replace('"ns":5}', '"ns":6}'))
    Dotnet(events, _results(tmp_path), 0).save(tmp_path / "run")
    join = SuiteJoin.read(tmp_path / "run/marks.jsonl")
    calls = join.run_folder(tmp_path / "run").calls
    assert [(call.method, call.target, call.status, call.request_body) for call in calls] == [
        ("GET", "/p", 200, b""),
        ("POST", "/q", None, b"abc"),
    ]
    assert join.unanswered == 1


def test_existing_recording_is_refused_before_running_tests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from lesstests.suite.dotnet import main

    monkeypatch.setattr(sys, "argv", ["dotnet", "--record", str(tmp_path)])
    with pytest.raises(SystemExit):
        main()


@pytest.mark.parametrize(
    ("runner", "first", "second", "selection"),
    [
        ("mstest", "List:List (3)", "List:custom case", r"(FullyQualifiedName=App.Tests.List&Name=List \(3\))"),
        ("nunit", "List(3)", "custom case", "test == 'App.Tests.List(3)'"),
    ],
)
def test_distinct_runner_rows_require_exact_ids_and_order(
    tmp_path: Path, runner: str, first: str, second: str, selection: str
) -> None:
    events, trx = _events(tmp_path), _results(tmp_path, "NotExecuted")
    ids = ["App.Tests#" + first, "App.Tests#" + second]
    rows = events.read_text().splitlines()
    rows[-1] = rows[-1].replace('"ns":5', '"ns":6')
    rows.insert(4, rows[1].replace('"ns":2', '"ns":5'))
    events.write_text("\n".join(row.replace("App.Tests#List", ids[i // 3]) for i, row in enumerate(rows)))
    tree = ET.parse(trx)
    for i, case in enumerate(tree.findall(".//{*}UnitTestResult")):
        case.set("testName", ids[i].split("#")[1].split(":")[-1])
    if runner == "nunit":
        for i, method in enumerate(tree.findall(".//{*}TestMethod")):
            method.set("name", ids[i].split("#")[1])
    tree.write(trx)
    result = Dotnet(events, trx, 0, runner)
    result.save(tmp_path / "run")
    marks = tmp_path / "run/marks.jsonl"
    assert [json.loads(row)["outcome"] for row in marks.read_text().splitlines()] == ["passed", "skipped"]
    assert [row.test for row in SuiteJoin.read(marks).run_folder(marks.parent).calls] == ids
    assert Dotnet.selection(ids[:1], runner) == selection
    report = tmp_path / "report.xml"
    for wrong in [ids[:1], ids[::-1], ids + ids]:
        with pytest.raises(ValueError):
            result.report(wrong, report)
        assert not report.exists()
    result.report(ids, report)
    assert ET.parse(report).findall("testcase")[1].find("skipped") is not None
    events.write_text(events.read_text().replace(second, first))
    with pytest.raises(ValueError):
        Dotnet(events, trx, 0, runner)


@pytest.mark.parametrize("runner", ["nunit", "mstest"])
def test_runner_rejects_bad_names_and_escapes_filter_syntax(runner: str) -> None:
    for bad in [[], ["A"], ["A#"], ["A#B:1", "A#B:1"], ["A#N:X\nY"]]:
        with pytest.raises(ValueError):
            Dotnet.selection(bad, runner)
    name = "App.Tests#Get:one | two & (three)"
    if runner == "mstest":
        assert r"one \| two \& \(three\)" in Dotnet.selection([name], runner)
    else:
        assert Dotnet.selection(["C#Get('a')"], runner) == r"test == 'C.Get(\'a\')'"


@pytest.mark.parametrize(
    ("runner", "field", "row", "expected"),
    [
        ("nunit", "NUnit/Where", "custom case & <2>", "test == 'C.custom case & <2>'"),
        ("mstest", "RunConfiguration/TestCaseFilter", 'A:A ("a", 3)', r'(FullyQualifiedName=C.A&Name=A \("a", 3\))'),
    ],
)
def test_installed_runner_uses_native_filter_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: str, field: str, row: str, expected: str
) -> None:
    import subprocess
    import sys

    from lesstests.suite.dotnet import main

    def inspect(command: list[str], *, env: dict[str, str], check: bool) -> None:
        assert not check and env["LESSTESTS_DOTNET_REPAIR"] == "1"
        assert "--filter" not in command
        settings = ET.parse(command[command.index("--settings") + 1])
        assert settings.findtext(field) == expected
        raise RuntimeError("checked settings")

    monkeypatch.chdir(tmp_path)
    argv = ["dotnet", "--runner", runner]
    monkeypatch.setattr(sys, "argv", [*argv, "--install"])
    main()
    assert Path("LessTests.cs").read_text().startswith(f"#define {runner.upper()}\n")
    Path("pick").write_text("C#" + row + "\n")
    monkeypatch.setattr(sys, "argv", [*argv, "--file", "pick", "--report", "report.xml"])
    monkeypatch.setattr(subprocess, "run", inspect)
    with pytest.raises(RuntimeError, match="checked settings"):
        main()


@pytest.mark.parametrize("record", [False, True])
def test_failed_dotnet_suite_publishes_evidence_but_exits_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, record: bool
) -> None:
    import subprocess
    import sys

    from lesstests.suite.dotnet import main

    def failed(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess:
        folder = Path(command[command.index("--results-directory") + 1])
        _events(folder)
        _results(folder, "Failed").rename(folder / "r.trx")
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.chdir(tmp_path)
    Path("pick").write_text("App.Tests#List\n")
    args = ["--record", "run"] if record else ["--file", "pick", "--report", "report.xml"]
    monkeypatch.setattr(sys, "argv", ["dotnet", *args])
    monkeypatch.setattr(subprocess, "run", failed)
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    if record:
        assert SuiteJoin.read(Path("run/marks.jsonl")).marks[0].outcome == "failed"
    else:
        assert ET.parse("report.xml").find("testcase/failure") is not None


def test_xunit_rejects_a_multiline_method_in_the_recording(tmp_path: Path) -> None:
    events, trx = _events(tmp_path), _results(tmp_path)
    events.write_text(events.read_text().replace("List", "List\\nMore"))
    trx.write_text(trx.read_text().replace("List", "List&#10;More"))
    with pytest.raises(ValueError, match="one line"):
        Dotnet(events, trx, 0)
