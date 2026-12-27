import contextlib
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.repair.runner import CommandRunner
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.layout import SuiteRecording

PYTEST = ["--", sys.executable, "-m", "pytest", "-q"]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COUNTER_PORT", port)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    shutil.copy(Path(__file__).parents[2] / "examples/test_counter.py", "test counter.py")
    return ["auto", "--upstream", port, "--out", "my run"]


def test_auto_checks_a_real_pick_and_keeps_the_first_run(project: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_PORT", "0")
    args = [*project, "--repair", "--before", 'echo "$API_PORT" >> resets', *PYTEST, "test counter.py"]
    cli.main(args)
    run = Path("my run")
    recording = SuiteRecording.load(run / "suite.jsonl")
    assert len(recording.calls) == 5
    assert (run / "pick/order.txt").read_text().splitlines() == recording.tests
    assert (run / "pick/cover.txt").read_text().splitlines() == recording.tests[1:3]
    assert (run / "checked/repaired.txt").read_text().splitlines() == recording.tests[:3]
    assert json.loads((run / "checked/repair.json").read_text())["green"]
    assert Path("resets").read_text().splitlines() == [os.environ["COUNTER_PORT"]] * 6
    assert os.environ["API_PORT"] == "0"
    exchanges = (run / "exchanges.jsonl").read_bytes()
    with pytest.raises(SystemExit) as stopped:
        cli.main(args)
    assert stopped.value.code == 2
    assert (run / "exchanges.jsonl").read_bytes() == exchanges


def test_auto_does_not_hide_a_refused_run(project: list[str], capfd: pytest.CaptureFixture[str]) -> None:
    """Requirement: A list that was green only in some of its runs says so."""
    Path("conftest.py").write_text(
        "import pathlib, pytest\n"
        "def pytest_sessionstart():\n"
        "    with open('starts', 'a') as file: file.write('x')\n"
        "    if pathlib.Path('starts').read_text() == 'xx': pytest.exit('No server', returncode=4)\n"
    )
    cli.main([*project, "--repair", *PYTEST, "test counter.py::test_reset"])
    output, errors = capfd.readouterr()
    assert errors.count("did not count") == 1
    assert "Run 1 did not count, exit code 4. Pytest exited with code 4 (command line usage error). See " in errors
    assert "green in 2 of 3 runs, 1 run did not count." in output


def test_auto_tells_when_a_repair_run_outlasts_the_recording(
    project: list[str], monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Requirement: A repair run that may hang names its output, once per run."""
    monkeypatch.setattr(CommandRunner, "PATIENCE", 0)
    cli.main(
        [
            *project,
            "--repair",
            f"sleep 1; {shlex.quote(sys.executable)} -m pytest {{tests}} --junitxml={{report}}",
            *PYTEST,
            "test counter.py::test_reset",
        ]
    )
    errors = capfd.readouterr().err
    assert errors.count("takes longer than the recording") == 2
    assert "my run/checked/runs/run-002/output.txt. Stop it with Ctrl+C." in errors


def test_auto_can_set_a_base_url_and_pick_at_a_budget(project: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    Path("conftest.py").write_text(
        """import os
from urllib.parse import urlsplit
url = urlsplit(os.environ["BASE_URL"])
assert url.scheme == "http" and url.hostname == "127.0.0.1"
os.environ["API_PORT"] = str(url.port)
"""
    )
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k 'increment or reset'")
    cli.main([*project, "--url-env", "BASE_URL", "--budget", "25", "--report", *PYTEST, "test counter.py"])
    assert "Pick at 25%" in Path("my run/pick/report.md").read_text()
    assert len(Path("my run/pick/25.txt").read_text().splitlines()) == 1
    assert len(Path("my run/pick/order.txt").read_text().splitlines()) == 3
    assert not Path("my run/checked").exists()


def test_an_all_failed_suite_leaves_its_recording_without_repair(project: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--repair", *PYTEST, "test counter.py::test_second_increment"])
    assert stopped.value.code == 1
    assert SuiteRecording.load(Path("my run/suite.jsonl")).outcomes == {
        "test counter.py::test_second_increment": "failed"
    }
    assert not Path("my run/pick").exists()
    assert not Path("my run/checked").exists()


def test_no_proxy_traffic_explains_which_variable_to_read(
    project: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    Path("test_quiet.py").write_text("def test_quiet(): pass")
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--port-env", "MY_PORT", *PYTEST, "test_quiet.py"])
    assert stopped.value.code == 1
    assert "No test sent a request through the proxy" in (error := capsys.readouterr().err)
    assert "MY_PORT" in error
    assert "in process" in error and "TestClient" in error and "HTTP server" in error
    assert not Path("my run/pick").exists()


def test_auto_names_passing_tests_whose_request_it_never_saw(
    project: list[str], refused_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("test_refused.py").write_text(
        f"""import socket
import pytest

def test_refused():
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", {refused_port}))
"""
    )
    cli.main([*project, *PYTEST, "test counter.py", "test_refused.py"])
    output = capsys.readouterr().out
    assert "1 passing test with no recorded request stayed out of the pool and pick." in output
    assert "test_refused.py::test_refused" in output


def test_auto_handles_runner_errors_and_missing_marks(project: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--", sys.executable, "-c", "raise SystemExit(17)"])
    assert stopped.value.code == 17
    with pytest.raises(SystemExit) as missing:
        cli.main([*project[:-1], "another run", "--", sys.executable, "-c", "pass"])
    assert missing.value.code == 2


def test_busy_port_never_starts_the_suite(project: list[str], refused_port: int) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--listen", str(refused_port), "--", "touch", "started"])
    assert stopped.value.code == 2
    assert not Path("started").exists()


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_interrupt_closes_proxy_and_stops_runner(project: list[str], sent: signal.Signals) -> None:
    """Requirement: A time limit or a closed terminal must not leave the runner alive in its own session."""
    script = """import os, signal, time
from pathlib import Path
Path('running').write_text(f"{os.getpid()} {os.environ['API_PORT']}")
try:
    os.kill(os.getppid(), SENT)
    time.sleep(30)
except KeyboardInterrupt:
    if SENT != signal.SIGINT:
        # The shell and the kernel can both report a closed terminal.
        os.kill(os.getppid(), SENT)
        time.sleep(0.5)
    Path("teardown").write_text("clean")
"""
    script = script.replace("SENT", str(int(sent)))
    command = [sys.executable, "-m", "lesstests", *project, "--", sys.executable, "-c", script]

    # A test run under nohup would pass its ignored SIGHUP on.
    default = partial(signal.signal, signal.SIGHUP, signal.SIG_DFL)
    result = subprocess.run(command, timeout=60, capture_output=True, preexec_fn=default)
    assert result.returncode == 128 + signal.SIGINT
    assert b"Run auto again" in result.stderr
    assert b"Traceback" not in result.stderr
    assert Path("teardown").read_text() == "clean"
    pid, port = map(int, Path("running").read_text().split())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))


@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize("kind", ["auto", "before", "repair", "daily-jvm"])
def test_a_signal_right_after_the_start_stops_the_runner_too(
    project: list[str], kind: str, sent: signal.Signals
) -> None:
    """Requirement: No moment may exist in which a signal ends lesstests and leaves its runner alive."""
    runner = [sys.executable, "-c", "import time; time.sleep(30)"]
    Path("tests.txt").write_text("test.py::one\n")
    Path("mvn").write_text("#!/bin/sh\nexec sleep 30\n")
    Path("mvn").chmod(0o700)
    plan = {"version": 1, "recorded": 0, "sources": {"Api#one": "d" * 64}, "dropped": {}}
    Path("daily.json").write_text(DailyPlan.encode(plan))
    repair = ["repair", "--order", "tests.txt", "--kept", "tests.txt", "--out", "checked", "--ids", "pytest"]
    arguments = {
        "auto": [*project, "--", *runner],
        "before": [*project, "--before", "sleep 30", "--", *runner],
        "repair": [*repair, "--run", "sleep 30; : {tests} {report}"],
        "daily-jvm": ["daily-jvm", "--runner", "junit", "--plan", "daily.json", "--", "./mvn", "test"],
    }[kind]
    script = f"""import os, subprocess, sys
from pathlib import Path
from lesstests import cli
from lesstests.suite.jvm import Listener

class Popen(subprocess.Popen):
    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        if options.get("start_new_session"):
            Path("pid").write_text(str(self.pid))
            os.kill(os.getpid(), {int(sent)})

subprocess.Popen = Popen
Listener.build = lambda *args, **options: None
cli.main(sys.argv[1:])
"""
    default = partial(signal.signal, signal.SIGHUP, signal.SIG_DFL)
    # An orphan would keep a pipe open and hold up the test.
    with Path("said").open("wb") as said:
        code = subprocess.run(
            [sys.executable, "-c", script, *arguments], timeout=60, stdout=said, stderr=said, preexec_fn=default
        ).returncode
    pid = int(Path("pid").read_text())
    try:
        with pytest.raises(ProcessLookupError):
            os.killpg(pid, 0)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGKILL)
    assert code == 128 + signal.SIGINT
    assert "Traceback" not in Path("said").read_text()


def test_a_mixed_suite_still_picks_and_repairs_but_exits_one(
    project: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(
            [*project, "--repair", *PYTEST, "test counter.py::test_second_increment", "test counter.py::test_reset"]
        )
    assert stopped.value.code == 1
    assert "1 failed" in (error := capsys.readouterr().err)
    assert "excluded from the pick" in error
    assert Path("my run/pick/cover.txt").read_text() == "test counter.py::test_reset\n"
    assert Path("my run/checked/repaired.txt").read_text() == "test counter.py::test_reset\n"
    assert json.loads(Path("my run/checked/repair.json").read_text())["green"]


@pytest.mark.parametrize("repair", [False, True])
def test_auto_preserves_recorded_failures_when_launcher_returns_zero(project: list[str], repair: bool) -> None:
    tests = ["test counter.py::test_reset", "test counter.py::test_second_increment"]
    launcher = f"import pytest\npytest.main({tests!r})"
    options = ["--repair", f"{shlex.quote(sys.executable)} -m pytest {{tests}} --junitxml={{report}}"] if repair else []
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, *options, "--", sys.executable, "-c", launcher])
    assert stopped.value.code == 1
    assert Path("my run/pick/cover.txt").read_text() == "test counter.py::test_reset\n"
    if repair:
        assert json.loads(Path("my run/checked/repair.json").read_text())["green"]


def test_auto_brackets_ipv6_in_proxy_and_direct_urls(tmp_path: Path) -> None:
    from lesstests.record.proxy import Address
    from lesstests.suite.auto import AutoRun

    run = AutoRun(Address("::1", 0), Address("2001:db8::1", 8070), tmp_path, "API_URL", True)
    assert run._environment(Address(run.listen.host, 8071))["API_URL"] == "http://[::1]:8071"
    assert run._environment(run.upstream)["API_URL"] == "http://[2001:db8::1]:8070"


def test_auto_uses_the_description_and_base_path_override(project: list[str]) -> None:
    spec = {"swagger": "2.0", "basePath": "/v1", "paths": {"/counter": {"get": {}}}}
    Path("api.json").write_text(json.dumps(spec))
    cli.main([*project, "--openapi", "api.json", "--base-path", "/", "--report", *PYTEST, "test counter.py"])
    assert "2 calls from OpenAPI" in Path("my run/pick/report.md").read_text()


@pytest.mark.parametrize(
    ("text", "message"), [(None, "missing.json"), ("{", "Check --openapi"), ("[]", "Check --openapi")]
)
def test_auto_checks_the_description_before_the_suite_runs(
    project: list[str], capsys: pytest.CaptureFixture[str], text: str | None, message: str
) -> None:
    """Requirement: a typing error in --openapi costs no full run and leaves the run folder free."""
    if text is not None:
        Path("missing.json").write_text(text)
    Path("test_ran.py").write_text("def test_ran(): open('ran', 'w').close()")
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--openapi", "missing.json", *PYTEST, "test_ran.py"])
    assert stopped.value.code == 2
    assert message in capsys.readouterr().err
    assert not Path("ran").exists() and not Path("my run").exists()


def test_the_reset_can_write_the_description(project: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: --before runs before the check of --openapi, and a missing file still stops the suite."""
    Path("source.json").write_text('{"swagger": "2.0", "paths": {"/counter": {"get": {}}}}')
    options = ["--openapi", "api.json", "--before"]
    with pytest.raises(SystemExit):
        cli.main([*project, *options, "touch other.json", *PYTEST, "test counter.py"])
    assert "Recording" not in (output := capsys.readouterr()).out and "api.json" in output.err
    cli.main([*project, "--out", "run", *options, "cp source.json api.json", *PYTEST, "test counter.py"])
    assert Path("run/pick/cover.txt").is_file()


@pytest.mark.parametrize("option", ["--budgets", "--keep", "--looks"])
def test_auto_names_reduce_for_its_options(project: list[str], capsys: pytest.CaptureFixture[str], option: str) -> None:
    """Requirement: an option of reduce says how to use it after auto instead of being an unknown argument."""
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, option, "50", "75", *PYTEST, "test counter.py"])
    assert stopped.value.code == 2
    assert f"auto has no {option}. " in (error := capsys.readouterr().err)
    assert "lesstests reduce --recording 'my run/suite.jsonl'" in error
    assert not Path("my run").exists()


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--upstream", "1000", "--in-process"],
        ["--in-process", "--listen", "1000"],
        ["--in-process", "--port-env", "API_PORT"],
        ["--in-process", "--url-env", "BASE_URL"],
    ],
)
def test_auto_chooses_one_recording_mode_before_reset(project: list[str], options: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["auto", *options, "--out", "run", "--before", "touch reset", *PYTEST, "test counter.py"])
    assert stopped.value.code == 2
    assert not Path("reset").exists()
    assert not Path("run").exists()


def test_auto_in_process_stops_on_zero_calls(project: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    Path("test_quiet.py").write_text("def test_quiet(): pass")
    with pytest.raises(SystemExit) as stopped:
        cli.main(["auto", "--in-process", "--out", "run", "--repair", *PYTEST, "test_quiet.py"])
    assert stopped.value.code == 1
    assert "No HTTP requests recorded" in capsys.readouterr().err
    assert not Path("run/pick").exists()
    assert not Path("run/checked").exists()


def test_auto_respects_an_explicit_repair_scope(project: list[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--repair", "--scope", "^.*$", *PYTEST, "test counter.py"])
    assert stopped.value.code == 1
    summary = json.loads(Path("my run/checked/repair.json").read_text())
    assert not summary["green"]
    assert summary["repairs"][0]["candidates"] == []


def test_auto_explains_deselection_during_default_repair(
    project: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    Path("pytest.ini").write_text("[pytest]\naddopts = -m 'not http_api'\nmarkers = http_api\n")
    Path("conftest.py").write_text(
        "import pytest\ndef pytest_collection_modifyitems(items):\n"
        "    for item in items: item.add_marker(pytest.mark.http_api)\n"
    )
    with pytest.raises(SystemExit, match="no tests collected"):
        cli.main([*project, "--repair", *PYTEST, "-m", "http_api", "test counter.py::test_reset"])
    error = capsys.readouterr().err
    assert "no tests collected" in error
    assert error.count("PYTEST_ADDOPTS='-m http_api'") == 1


def test_auto_explains_usage_error_during_default_repair(
    project: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    Path("pytest.ini").write_text("[pytest]\naddopts = --unknown-option\n")
    Path("api.ini").write_text("[pytest]\n")
    with pytest.raises(SystemExit):
        cli.main([*project, "--repair", *PYTEST, "-c", "api.ini", "test counter.py::test_reset"])
    error = capsys.readouterr().err
    assert "usage error" in error
    assert "PYTEST_ADDOPTS='-c api.ini'" in error


def test_repair_hint_quotes_only_setup_options(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite.runners import PytestSuite

    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    setup = ["-m", "api and not slow", "--ds=app.test", "--rootdir", "my dir", "-pno:randomly", "-o", "cache_dir=a b"]
    command = ["uv", "run", "python", "-m", "pytest", "-k", "something", "dir", *setup, "--", "-m", "unused"]
    PytestSuite(command).explain_missing(2)
    hint = capsys.readouterr().err.splitlines()[-1]
    assert shlex.split(shlex.split(hint)[0].removeprefix("PYTEST_ADDOPTS=")) == setup


def test_repair_hint_hides_private_values(capsys: pytest.CaptureFixture[str]) -> None:
    from lesstests.suite.runners import PytestSuite

    PytestSuite(["pytest", "-o", "api_token=private_value"]).explain_missing(4)
    error = capsys.readouterr().err
    assert "private_value" not in error
    assert "usage error" in error


def test_custom_repair_does_not_suggest_options(project: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit, match="no tests collected"):
        cli.main(
            [*project, "--repair", "exit 5 # {tests} {report}", *PYTEST, "-p", "no:cacheprovider", "test counter.py"]
        )
    assert "PYTEST_ADDOPTS" not in capsys.readouterr().err


def test_pytest_marker_is_not_a_module_launcher(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from lesstests.suite.runners import PytestSuite

    suite = PytestSuite(["pytest", "-m", "pytest", "tests"])
    assert suite.default_repair(tmp_path) == "pytest -p no:randomly {tests} --junitxml={report}"
    suite.explain_missing(5)
    assert "-m pytest" in capsys.readouterr().err


@pytest.mark.parametrize("ini", [True, False])
def test_the_check_runs_the_recorded_file_and_not_one_with_the_same_id(
    project: list[str], monkeypatch: pytest.MonkeyPatch, ini: bool
) -> None:
    """Requirement: Pytest names tests from its own root, so a file in the working folder can have the same ids."""
    pets = Path("services/pets/tests/test_counter.py")
    pets.parent.mkdir(parents=True)
    source = Path("test counter.py").read_text()
    Path("test counter.py").unlink()
    pets.write_text(source + '\n\ndef test_file():\n    open("ran", "a").write("pets ")\n')
    twin = Path("tests/test_counter.py")
    twin.parent.mkdir()
    names = [line.split("(")[0].removeprefix("def ") for line in source.splitlines() if line.startswith("def test")]
    twin.write_text('open("twin", "w").close()\n' + "".join(f"def {name}(): pass\n" for name in names))
    if ini:
        Path("services/pets/pytest.ini").write_text("[pytest]\n")
        target = ["services/pets/tests"]
    else:
        target = ["--rootdir", "services/pets", "services/pets/tests"]
        monkeypatch.setenv("PYTEST_ADDOPTS", "--rootdir services/pets")
    cli.main([*project, "--repair", *PYTEST, *target])
    ids = Path("my run/checked/repaired.txt").read_text().splitlines()
    assert {test.partition("::")[0] for test in ids} == {"tests/test_counter.py"}
    assert len(ids) == 3
    assert not Path("twin").exists()
    assert not Path("my run/pytest.root").exists()


@pytest.mark.parametrize(("config", "folder", "target"), [(".", "backend", "tests"), ("backend", ".", "backend/tests")])
def test_default_repair_finds_ids_from_another_pytest_root(
    project: list[str], monkeypatch: pytest.MonkeyPatch, config: str, folder: str, target: str
) -> None:
    root = Path.cwd()
    tests = root / "backend" / "tests"
    tests.mkdir(parents=True)
    Path("test counter.py").rename(tests / "test_counter.py")
    (root / config / "pytest.ini").write_text("[pytest]\n")
    monkeypatch.chdir(root / folder)
    cli.main([*project, "--repair", *PYTEST, target])
    file = "backend/tests/test_counter.py" if config == "." else "tests/test_counter.py"
    ids = Path("my run/checked/repaired.txt").read_text().splitlines()
    assert len(ids) == 3 and {test.partition("::")[0] for test in ids} == {file}


def test_a_path_in_the_pytest_settings_cannot_make_the_pick_look_green(
    project: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: With the test file in addopts every check runs the whole suite, so no list was checked."""
    Path("pytest.ini").write_text("[pytest]\naddopts = 'test counter.py'\n")
    with pytest.raises(SystemExit) as stopped:
        cli.main([*project, "--repair", *PYTEST])
    assert stopped.value.code
    text = capsys.readouterr()
    assert "not in the list" in f"{stopped.value.code} {text.err}"
    assert "green" not in text.out
    assert not Path("my run/checked/repaired.txt").exists()
