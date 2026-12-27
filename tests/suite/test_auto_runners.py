import os
import shlex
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


@pytest.mark.parametrize(
    ("command", "name"),
    [
        ("npx jest", "jest"),
        ("npm exec -- vitest run", "vitest"),
        ("./node_modules/.bin/mocha", "mocha"),
        ("pnpm exec playwright test", "playwright"),
    ],
)
def test_node_recording_and_repair_share_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, name: str
) -> None:
    from lesstests.suite.runners import suite_for

    monkeypatch.chdir(tmp_path)
    filters = ["a ' file", "--grep=some $value"]
    suite = suite_for([*shlex.split(command), *filters])
    args = suite.recording(tmp_path, {})
    assert args[:1] == ["node"]
    assert Path(args[1]).name == "run.cjs"
    assert args[2:] == [name, "--marks", str(tmp_path / "marks.jsonl"), "--", *filters]
    runner = suite.runner("", tmp_path, {}, None)
    assert shlex.split(runner.command) == [*args[:3], "--file", "{file}", "--report", "{report}", "--", *filters]


def test_override_the_runner() -> None:
    from lesstests.suite.runners import NodeSuite, PytestSuite, suite_for

    assert suite_for(["npx", "jest", "api"], "mocha") == NodeSuite(["api"], "mocha")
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


@pytest.mark.parametrize(
    ("command", "code"),
    [
        ("jest", 0),
        ("vitest run", 0),
        ("mocha", 0),
        ("mocha", 2),
        ("playwright test", 0),
    ],
)
def test_recorded_failures_survive_the_launcher_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    code: int,
    upstream: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    script = Path("node")
    script.write_text(
        f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
assert os.environ["API_PORT"] != "{upstream}"
{REQUEST}
path = Path(sys.argv[sys.argv.index("--marks")+1])
with path.open("w") as file:
    for i, outcome in enumerate(["passed", "failed", "failed"]):
        start = started if not i else ended+i
        print(json.dumps(dict(test="T#case"+str(i), outcome=outcome, start_ns=start, end_ns=ended+i+1)), file=file)
sys.exit({code})
"""
    )
    script.chmod(0o755)
    args = ["auto", "--upstream", upstream, "--report", "--out", "my run", "--", *command.split()]
    with pytest.raises(SystemExit) as stopped:
        cli.main(args)
    assert stopped.value.code == 1
    assert Path("my run/pick/cover.txt").read_text() == "T#case0\n"
    assert Path("my run/pick/report.html").exists()


@pytest.mark.parametrize("command", ["uv run pytest", "uv run python -m pytest", "python3 -m pytest"])
def test_pytest_repair_reuses_the_launcher(command: str, tmp_path: Path) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for([*command.split(), "tests"])
    assert suite.runner("", tmp_path, {}, None).command == command + " -p no:randomly {tests} --junitxml={report}"


def test_a_custom_command_reads_xml_and_rejects_missing_inputs(tmp_path: Path) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for(["jest"])
    command = (
        """echo '<testsuite><testcase classname="A" name="a"/></testsuite>' > {reports}/TEST-A.xml && cat {file}"""
    )
    assert suite.runner(command, tmp_path, {}, None)(["A#a"]) == set()
    with pytest.raises(ValueError, match="--repair"):
        suite.runner("run {file}", tmp_path, {}, None)
    with pytest.raises(ValueError, match="placeholder"):
        suite_for(["jest", "pattern{tests}"]).runner("", tmp_path, {}, None)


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


@pytest.mark.parametrize(
    ("command", "name"),
    [("npx jest", "jest"), ("vitest run", "vitest"), ("mocha", "mocha"), ("node --test", "node")],
)
def test_in_process_node_uses_the_same_files_but_no_recorder_for_repair(
    tmp_path: Path, command: str, name: str
) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for([*command.split(), "test/a b.js"])
    args = suite.recording(tmp_path, {}, in_process=True)
    assert args[2:] == [name, "--in-process", str(tmp_path), "--", "test/a b.js"]
    assert shlex.split(suite.default_repair(tmp_path)) == [
        *args[:3],
        "--file",
        "{file}",
        "--report",
        "{report}",
        "--",
        "test/a b.js",
    ]


@pytest.mark.parametrize("command", ["node --test", "node --test --watch x.js", "playwright test x.js"])
def test_in_process_rejects_unsupported_node_commands_before_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["auto", "--in-process", "--out", "run", "--before", "touch reset", "--", *command.split()])
    assert stopped.value.code == 2
    assert not Path("reset").exists()
    assert not Path("run").exists()


@pytest.mark.parametrize(
    ("command", "options"),
    [
        ("node --test", []),
        ("npx tsx --test", ["--import", "tsx"]),
        ("node --import tsx --env-file=.env --test", ["--import", "tsx", "--env-file=.env"]),
    ],
)
def test_node_test_keeps_the_loader_of_a_typescript_suite(tmp_path: Path, command: str, options: list[str]) -> None:
    from lesstests.suite.runners import suite_for

    suite = suite_for([*shlex.split(command), "a.test.ts", "b.test.ts"])
    args = suite.recording(tmp_path, {}, in_process=True)
    assert args[: len(options) + 1] == ["node", *options]
    assert args[len(options) + 2 :] == ["node", "--in-process", str(tmp_path), "--", "a.test.ts", "b.test.ts"]
    runner = suite.runner("", tmp_path, {}, None)
    assert shlex.split(runner.command)[: len(options) + 1] == ["node", *options]


@pytest.mark.parametrize(
    "command", ["node a.js", "tsx a.ts", "tsx --test", "node --test --watch a.js", "node --test-only --test a.js"]
)
def test_node_test_refuses_a_command_it_cannot_repeat(command: str) -> None:
    from lesstests.suite.runners import suite_for

    with pytest.raises(ValueError, match="explicit test files after"):
        suite_for(shlex.split(command))
