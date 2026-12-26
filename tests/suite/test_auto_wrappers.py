import os
import shlex
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from lesstests import cli
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.runners import WrapperSuite, suite_for


@pytest.mark.parametrize(
    ("runner", "module", "args", "record", "replay"),
    [
        ("php", "php", ["tests/api suite"], ["--", "tests/api suite"], ["--", "tests/api suite"]),
        ("php", "php", ["--pest", "--", "test"], ["--pest", "--", "test"], ["--pest", "--", "test"]),
        ("rails", "ruby", ["--rspec", "a'b.rb"], ["--rspec", "a'b.rb"], ["--rspec", "a'b.rb"]),
        ("rails", "ruby", ["--rack", "a.rb"], ["--rack", "a.rb"], ["--rack", "a.rb"]),
        ("rails", "ruby", ["--rack", "--rspec", "a.rb"], ["--rack", "--rspec", "a.rb"], ["--rack", "--rspec", "a.rb"]),
        (
            "go",
            "go",
            ["--serial", "extra.go", "--run", "^Test$"],
            ["--serial", "extra.go", "--run", "^Test$"],
            ["--serial", "extra.go"],
        ),
        ("go", "go", ["--run=Pets", "--serial"], ["--run=Pets", "--serial"], ["--serial"]),
        (
            "dotnet",
            "dotnet",
            ["--filter=Class", "--runner", "nunit"],
            ["--filter=Class", "--runner", "nunit"],
            ["--runner", "nunit"],
        ),
        ("phoenix", "elixir", ["test/a.exs"], ["test/a.exs"], []),
        ("rust", "rust", ["--test", "api"], ["--test", "api"], ["--test", "api"]),
        ("behave", "behave", ["features"], ["--", "features"], ["--", "features"]),
    ],
)
def test_wrapper_uses_the_same_launcher_and_only_the_replay_options(
    tmp_path: Path, runner: str, module: str, args: list[str], record: list[str], replay: list[str]
) -> None:
    suite = suite_for(args, runner)
    command = [sys.executable, "-m", "lesstests.suite." + module]
    actual = suite.recording(tmp_path, {"LESSTESTS_CONTROL_PORT": "1234"})
    if runner in ("rust", "behave"):
        target = ["--control", "1234"]
    elif runner in ("dotnet", "go"):
        target = ["--record", str(tmp_path / "suite.jsonl" if runner == "go" else tmp_path)]
    else:
        target = ["--out", str(tmp_path)]
    assert actual == [*command, *target, *record]
    assert shlex.split(suite.default_repair(tmp_path)) == [
        *command,
        "--file",
        "{file}",
        "--report",
        "{report}",
        *replay,
    ]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("PYTHONPATH", str(tmp_path) + os.pathsep + str(Path(cli.__file__).resolve().parents[1]))
    return tmp_path


def _executable(path: Path, body: str) -> None:
    if os.name == "nt":
        pytest.skip("Uses POSIX executables")
    path.write_text("#!/usr/bin/env python3\nimport os, sys, json\nfrom pathlib import Path\n" + body)
    path.chmod(0o700)


@pytest.mark.parametrize("runner", ["dotnet", "phoenix"])
def test_direct_wrappers_join_once_and_repair_twice(project: Path, runner: str) -> None:
    _executable(
        project / "dotnet",
        """
info = Path(os.environ["LESSTESTS_DOTNET"])
info.write_text('{"start":"App.Tests#List","ns":1}\\n{"ns":2,"method":"GET","target":"/p","status":200}\\n'
                '{"end":"App.Tests#List","ns":3}\\n')
replay = os.environ["LESSTESTS_DOTNET_REPAIR"] == "1"
assert sys.argv[-1] == ("FullyQualifiedName=App.Tests.List" if replay else "Class")
(info.parent / "r.trx").write_text('''<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010">
<TestDefinitions><UnitTest id="a"><TestMethod className="App.Tests" name="List" /></UnitTest></TestDefinitions>
<Results><UnitTestResult testId="a" outcome="Passed" /></Results></TestRun>''')
""",
    )
    _executable(
        project / "elixir",
        """
test = "test/pets_test.exs:8#PetsTest.test list"
assert sys.argv[-1] == ("test/pets_test.exs:8" if os.environ.get("LESSTESTS_EXPECT") else "test")
events = [["owner", test], "request", {"test":test,"method":"GET","target":"/p","status":200},["passed",test],"done"]
Path(os.environ["LESSTESTS_EVENTS"]).write_text("".join(json.dumps(x) + "\\n" for x in events))
""",
    )
    args = ["--filter", "Class"] if runner == "dotnet" else ["test"]
    cli.main(["auto", "--out", "my run", "--runner", runner, "--report", "--repair", "--", *args])
    _check(project / "my run")


def _check(out: Path) -> None:
    suite = SuiteRecording.load(out / "suite.jsonl")
    assert [call.target for call in suite.calls] == ["/p"]
    assert (out / "checked/repaired.txt").read_text().splitlines() == suite.tests
    assert len(list((out / "checked/runs").iterdir())) == 2
    assert (out / "pick/report.md").is_file()
    assert not (out / "recording").exists()


@pytest.mark.parametrize("runner", ["rust", "robot", "behave"])
def test_control_wrappers_record_with_proxy_and_repair_directly(project: Path, runner: str) -> None:
    _executable(
        project / "cargo",
        """
target = {"name":"api","kind":["test"]}
print(json.dumps({"reason":"compiler-artifact","target":target,"executable":str(Path("api").resolve())}))
""",
    )
    _executable(
        project / "api",
        """
import urllib.request
if "--list" in sys.argv:
    print("list: test")
else:
    urllib.request.urlopen(os.environ["BASE"] + "/p").read()
    print("running 1 test\\ntest list ... ok")
    print("test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s")
""",
    )
    (project / "robot").mkdir()
    (project / "robot/__init__.py").touch()
    (project / "robot/run.py").write_text("""
import os, urllib.request
from types import SimpleNamespace
class RobotFramework:
    def parse_arguments(self, args):
        assert args == ["--variable", "BASE:" + os.environ["BASE"], "cases"]
        return {}, ["cases"]
    def execute(self, *paths, listener, prerunmodifier):
        case = SimpleNamespace(source="api.robot", name="list")
        suite = SimpleNamespace(all_tests=[case], tests=[case], suites=[], remove_empty_suites=lambda: None)
        prerunmodifier[0].visit_suite(suite)
        listener[0].start_test(case, None)
        urllib.request.urlopen(os.environ["BASE"] + "/p").read()
        listener[0].end_test(case, SimpleNamespace(status="PASS"))
        return 0
""")
    if runner == "behave":
        (project / "behave").mkdir()
        (project / "behave/__init__.py").touch()
        (project / "behave/configuration.py").write_text("""
class Configuration:
    jobs, dry_run, runner = 1, False, "behave.runner:Runner"
    def __init__(self, args):
        assert args == ["cases"]
""")
        (project / "behave/model.py").write_text("""
import os, urllib.request
from types import SimpleNamespace
class Scenario:
    filename, line, name, _row = "features/test.feature", 11, "", None
    status = SimpleNamespace(name="passed")
    def should_run(self, config):
        return True
    def run(self, runner):
        urllib.request.urlopen(os.environ["BASE"] + "/p").read()
        return False
""")
        (project / "behave/__main__.py").write_text("""
from types import SimpleNamespace
from behave.model import Scenario
def run_behave(config):
    return int(Scenario().run(SimpleNamespace(config=config, aborted=False)))
""")
    paths: list[str] = []

    class Api(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            paths.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Api) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            args = ["--test", "api"] if runner == "rust" else ["cases"]
            cli.main(
                [
                    "auto",
                    "--upstream",
                    str(server.server_port),
                    "--url-env",
                    "BASE",
                    "--runner",
                    runner,
                    "--repair",
                    "--out",
                    "run",
                    "--report",
                    "--",
                    *args,
                ]
            )
        finally:
            server.shutdown()
            thread.join()
    assert paths == ["/p"] * 3
    _check(project / "run")


def test_no_go_hook_explains_the_fix_and_preserves_wrapper_status(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _executable(project / "go", "raise SystemExit(0)")
    with pytest.raises(SystemExit) as error:
        cli.main(["auto", "--runner", "go", "--out", "run", "--repair"])
    assert error.value.code == 2
    assert "lessTestsServeHTTP" in capsys.readouterr().err
    assert not (project / "run/pick").exists()


@pytest.mark.parametrize(
    "runner,args", [("robot", []), ("go", ["--upstream", "1"]), ("go", ["--", "--install", "pets"])]
)
def test_bad_options_stop_before_reset(project: Path, runner: str, args: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["auto", "--runner", runner, "--out", "run", "--before", "touch reset", *args])
    assert error.value.code == 2
    assert not (project / "reset").exists()
    assert not (project / "run").exists()


def test_control_error_keeps_runner_exit_and_hint(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _executable(project / "cargo", "raise SystemExit(1)")
    with pytest.raises(SystemExit) as error:
        cli.main(["auto", "--runner", "rust", "--upstream", "1", "--out", "run", "--", "--test", "api"])
    assert error.value.code == 2
    assert "Cargo test target" in capsys.readouterr().err
    assert not (project / "run/pick").exists()


def test_control_without_marks_preserves_reset_error(project: Path) -> None:
    with pytest.raises(SystemExit, match="--before command failed"):
        cli.main(
            ["auto", "--runner", "rust", "--upstream", "1", "--out", "run", "--before", "exit 1", "--", "--test", "api"]
        )


def test_wrapper_failure_leaves_recording_without_a_pick(project: Path) -> None:
    _executable(
        project / "elixir",
        """
test = "test/pets_test.exs:8#PetsTest.test list"
events = [["owner", test], "request", {"test":test,"method":"GET","target":"/p","status":200},["passed",test],
          ["owner", "red"], ["failed", "red"], "done"]
Path(os.environ["LESSTESTS_EVENTS"]).write_text("".join(json.dumps(x) + "\\n" for x in events))
raise SystemExit(2)
""",
    )
    with pytest.raises(SystemExit) as error:
        cli.main(["auto", "--runner", "phoenix", "--out", "run", "--repair", "--", "test"])
    assert error.value.code == 1
    assert SuiteRecording.load(project / "run/suite.jsonl").outcomes["red"] == "failed"
    assert not (project / "run/pick").exists()
    assert not (project / "run/checked").exists()


def test_wrapper_can_leave_an_extra_file(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(WrapperSuite, "_launcher", lambda self: [sys.executable, "wrapper.py"])
    (project / "wrapper.py").write_text("""
import sys
from pathlib import Path
from lesstests.suite.layout import Call, SuiteRecording
out = Path(sys.argv[2])
SuiteRecording(["pets"], {"pets": "passed"}, [Call("pets", "GET", "/pets", 200)]).save(out / "suite.jsonl")
(out / "results.xml").write_text("<testsuite/>")
""")
    cli.main(["auto", "--runner", "php", "--out", "run", "--", "tests/Feature"])
    assert (project / "run/recording/results.xml").read_text() == "<testsuite/>"
    assert (project / "run/pick/cover.txt").read_text().splitlines() == ["pets"]
    assert SuiteRecording.load(project / "run/suite.jsonl").tests == ["pets"]
