import json
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.php import PhpTests, main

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
        if env.get("SELECTED_CASES") != "missing":
            (folder / "expected").write_text(env.get("SELECTED_CASES", "3"))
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


PEST_IDS = [
    'Tests.FirstTest#it gets :dataset with data set "dataset "first""',
    'Tests.FirstTest#it gets :dataset with data set "dataset "second""',
    "Tests.FirstTest#same description",
    "Tests.OtherTest#same description",
]


def _pest(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
    report = Path(command[command.index("--log-junit") + 1])
    assert "vendor/bin/pest" in command
    helper = Path(command[2].removeprefix("auto_prepend_file="))
    assert command[1] == "-d" and helper.name == "pest.php" and helper.is_file()
    ids = PEST_IDS
    if "--filter" in command:
        ids = PEST_IDS[1:2]
        assert command[command.index("--filter") + 1] == PhpTests.pattern(ids)
        assert "LESSTESTS_PHP_RUN" not in env
    else:
        folder = Path(env["LESSTESTS_PHP_RUN"])
        (folder / "expected").write_text(str(len(ids)))
        windows = []
        calls = []
        for i, test in enumerate(ids):
            owner, _, name = test.partition("#")
            method = owner.replace(".", "\\") + "::" + name
            windows.append(dict(method=method, start_ns=i * 10, end_ns=i * 10 + 5))
            calls.append(dict(ns=i * 10 + 1, method="GET", target=f"/{i}", status=200, request_body="", answer_body=""))
        if "SWAP_ROWS" in env:
            windows[0], windows[1] = windows[1], windows[0]
        for filename, rows in [("windows", windows), ("exchanges", calls)]:
            (folder / f"{filename}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    cases = []
    for test in ids:
        owner, _, name = test.partition("#")
        outcome = {PEST_IDS[2]: "<skipped/>", PEST_IDS[3]: "<error/>"}.get(test, "")
        cases.append(f"<testcase classname='{owner}' name='{name}'>{outcome}</testcase>")
    report.write_text(f"<testsuite>{''.join(cases)}</testsuite>")
    return subprocess.CompletedProcess(command, 2 if PEST_IDS[3] in ids else 0)


def test_pest_keeps_data_sets_files_and_requests_before_skips_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", _pest)
    runner = PhpTests(["tests"], pest=True)
    output = tmp_path / "run"
    monkeypatch.setattr("sys.argv", ["php", "--pest", "--out", str(output), "--", "tests"])
    assert main() == 2
    head, *calls = map(json.loads, (output / "suite.jsonl").read_text().splitlines())
    assert head["tests"] == PEST_IDS
    assert list(head["outcomes"].values()) == ["passed", "passed", "skipped", "failed"]
    assert [(row["test"], row["target"]) for row in calls] == [(test, f"/{i}") for i, test in enumerate(PEST_IDS)]
    report = tmp_path / "replay.xml"
    assert runner.run(PEST_IDS[1:2], report) == 0
    assert PhpTests.results(report, 0) == {PEST_IDS[1]: "passed"}
    monkeypatch.setenv("SWAP_ROWS", "yes")
    with pytest.raises(ValueError, match="disagree"):
        runner.record(tmp_path / "swapped")


@pytest.mark.parametrize("flag", ["--parallel", "--parallel=true", "-p"])
def test_pest_refuses_parallel_before_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    monkeypatch.setattr("sys.argv", ["php", "--pest", "--out", str(tmp_path / "run"), "--", "tests", flag])
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("Started parallel Pest"))
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "serial" in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


@pytest.mark.skipif(shutil.which("php") is None, reason="needs the PHP CLI")
def test_pest_filter_compares_file_and_data_set_before_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.suite import php

    if subprocess.run(["php", "-r", "exit(PHP_VERSION_ID < 80000 ? 1 : 0);"], check=False).returncode:
        pytest.skip("needs PHP 8")
    monkeypatch.delenv("LESSTESTS_PHP_RUN", raising=False)
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/autoload.php").touch()
    helper = Path(php.__file__).parent / "plugin/pest.php"
    script = r"""
namespace PHPUnit\Event\Code;
class TestMethod {
    function __construct(private string $file, private string $name) {}
    function valueObjectForEvents() { return $this; }
    function className() { return 'P\\Tests\\'.$this->file; }
    function testDox() { return $this; }
    function prettifiedMethodName() { return $this->name; }
}
require $argv[1];
if (class_exists('LessTests\\Recorder', false)) exit(2);
$cases = [
    new TestMethod('FirstTest', 'it gets :dataset with data set "dataset "first""'),
    new TestMethod('FirstTest', 'it gets :dataset with data set "dataset "second""'),
    new TestMethod('FirstTest', 'same description'),
    new TestMethod('OtherTest', 'same description'),
];
$filter = new \PHPUnit\Runner\Filter\IncludeNameFilterIterator(new \RecursiveArrayIterator($cases), $argv[2]);
echo json_encode(array_keys(iterator_to_array($filter)));
"""
    result = subprocess.run(
        ["php", "-r", script, str(helper), PhpTests.pattern(PEST_IDS[1::2])],
        cwd=tmp_path,
        capture_output=True,
        check=True,
    )
    assert json.loads(result.stdout) == [1, 3]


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


def test_pest_keeps_the_failed_example_when_a_laravel_exception_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        result = _pest(command, env=env, check=check)
        path = Path(env["LESSTESTS_PHP_RUN"]) / "exchanges.jsonl"
        rows = path.read_text().splitlines()
        rows[-1] = json.dumps({"ns": 31, "error": "No RequestHandled event"})
        path.write_text("\n".join(rows) + "\n")
        return result

    monkeypatch.setattr(subprocess, "run", run)
    output = tmp_path / "run"
    assert PhpTests(["tests"], pest=True).record(output) == 2
    head, *calls = map(json.loads, (output / "suite.jsonl").read_text().splitlines())
    assert head["outcomes"][PEST_IDS[-1]] == "failed"
    assert [row["test"] for row in calls] == PEST_IDS[:-1]
    message = capsys.readouterr().out
    assert "3 requests in 4 Pest tests" in message
    assert "1 with no answer" in message


@pytest.mark.parametrize("selected", ["4", "missing"])
def test_phpunit_stopped_before_all_selected_cases_even_when_windows_and_xml_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selected: str
) -> None:
    monkeypatch.setattr(subprocess, "run", _phpunit)
    monkeypatch.setenv("SELECTED_CASES", selected)
    with pytest.raises(ValueError, match="PHPUnit stopped early"):
        PhpTests(["tests/Feature"]).record(tmp_path / "run")
    assert not (tmp_path / "run/suite.jsonl").exists()


def test_a_truncated_phpunit_report_explains_how_to_retry(tmp_path: Path) -> None:
    report = tmp_path / "result.xml"
    report.write_text("<testsuite><testcase")
    with pytest.raises(ValueError, match="Run PHPUnit again"):
        PhpTests.results(report, 1)


@pytest.mark.skipif(shutil.which("php") is None, reason="needs the PHP CLI")
def test_symfony_records_only_main_requests_on_both_event_apis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.suite import php

    monkeypatch.setenv("LESSTESTS_PHP_RUN", str(tmp_path))
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/autoload.php").touch()
    helper = Path(php.__file__).parent / "plugin/lesstests.php"
    script = r"""
namespace PHPUnit\Runner;
interface BeforeTestHook {}
interface AfterTestHook {}
require $argv[1];
class Event {
    public $main;
    function __construct($main) { $this->main = $main; }
    function getRequest() { return $this; }
    function getResponse() { return $this; }
    function getRealMethod() { return 'GET'; }
    function getRequestUri() { return '/' . get_class($this); }
    function getStatusCode() { return 200; }
    function getContent() { return '{}'; }
}
class Legacy extends Event {
    function isMasterRequest() { return $this->main; }
}
class Current extends Event {
    function isMainRequest() { return $this->main; }
}
\LessTests\Recorder::begin();
foreach ([false, true] as $main) {
    foreach ([new Legacy($main), new Current($main)] as $event) {
        \LessTests\Recorder::request($event);
        \LessTests\Recorder::terminate($event);
    }
}
\LessTests\Recorder::end('example');
"""
    subprocess.run(["php", "-r", script, str(helper)], cwd=tmp_path, check=True)
    calls = (tmp_path / "exchanges.jsonl").read_text().splitlines()
    assert [json.loads(row)["target"] for row in calls] == [r"/PHPUnit\Runner\Legacy", r"/PHPUnit\Runner\Current"]
