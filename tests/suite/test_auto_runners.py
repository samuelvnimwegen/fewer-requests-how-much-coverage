import sys
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from lesstests import cli


def test_unknown_runner_explains_override_before_creating_a_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "run"
    with pytest.raises(SystemExit) as stopped:
        cli.main(["auto", "--upstream", "1", "--out", str(out), "--", "unknown-suite"])
    assert stopped.value.code == 2
    assert "--runner" in capsys.readouterr().err
    assert not out.exists()


def test_override_the_runner() -> None:
    from lesstests.suite.runners import PytestSuite, suite_for

    assert suite_for(["./custom"], "pytest") == PytestSuite(["./custom"])


@pytest.fixture
def upstream(tmp_path: Path) -> Iterator[str]:
    (tmp_path / "test").write_text("ok")
    handler = partial(SimpleHTTPRequestHandler, directory=tmp_path)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield str(server.server_port)
        finally:
            server.shutdown()
            thread.join()


REQUEST = """
import time, urllib.request
started = time.time_ns()
with urllib.request.urlopen("http://127.0.0.1:" + os.environ["API_PORT"] + "/test") as response:
    assert response.read() == b"ok"
ended = time.time_ns()
"""


@pytest.mark.parametrize("command", ["uv run pytest", "uv run python -m pytest", "python3 -m pytest"])
def test_pytest_repair_reuses_the_launcher(command: str, tmp_path: Path) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for([*command.split(), "tests"])
    assert suite.runner("", tmp_path, {}, None).command == command + " -p no:randomly {tests} --junitxml={report}"


def test_a_custom_command_reads_xml_and_rejects_missing_inputs(tmp_path: Path) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for(["pytest"])
    command = (
        """echo '<testsuite><testcase classname="test_a" name="a"/></testsuite>' > {reports}/TEST-A.xml && cat {file}"""
    )
    assert suite.runner(command, tmp_path, {}, None)(["test_a.py::a"]) == set()
    with pytest.raises(ValueError, match="--repair"):
        suite.runner("run {file}", tmp_path, {}, None)
    with pytest.raises(ValueError, match="placeholder"):
        suite_for(["{tests}/pytest"]).runner("", tmp_path, {}, None)


def test_a_crashed_launcher_with_only_passing_marks_makes_no_pick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, upstream: str
) -> None:
    monkeypatch.chdir(tmp_path)
    script = f"""
import json, os, shlex
from pathlib import Path
marks = Path(shlex.split(os.environ["PYTEST_ADDOPTS"])[-1])
{REQUEST}
marks.write_text(json.dumps(dict(test="test.py::one", start_ns=started, end_ns=ended, outcome="passed")))
raise SystemExit(1)
"""
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["auto", "--upstream", upstream, "--out", "run", "--", sys.executable, "-c", script])
    assert stopped.value.code == 1
    assert not Path("run/pick").exists()
