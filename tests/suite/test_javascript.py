import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.repair.runner import CommandRunner, JUnitIds
from lesstests.suite.watch import SuiteJoin, Watch


@pytest.mark.parametrize("runner", ["jest", "vitest"])
def test_watch_prints_only_the_requested_command(
    runner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def serve(watch, ready):
        with watch:
            ready()

    monkeypatch.setattr(Watch, "serve", serve)
    folder = tmp_path / "run ' one"
    cli.main(["watch", "--runner", runner, "--listen", "0", "--upstream", "1", "--out", str(folder)])
    _, command = capsys.readouterr().out.splitlines()
    script = Watch.plugin_folder() / "run.cjs"
    assert script.is_file()
    assert shlex.split(command) == ["node", str(script), runner, "--marks", str(folder / "marks.jsonl")]


@pytest.fixture
def node() -> str:
    executable = shutil.which("node")
    if executable is None:
        pytest.skip("Node is not installed")
    return executable


def test_worker_times_include_hooks_and_retries(node: str, tmp_path: Path) -> None:
    marks = tmp_path / "marks.jsonl"
    script = r"""
const Marks = require(process.argv[1]);
const m = new Marks();
const titles = ["outer/name", "nested", "line\n#&<>\x22"];
for (const test of ["first", "second"]) m.select(test, "a b.ts", titles);
m.select("skip", "a b.ts", ["pending"]);
m.enter("suite");
m.end("skip", "skipped");
m.start("first");
m.end("first", "failed");
m.start("second");
m.end("second", "passed");
m.start("first");
m.end("first", "passed");
m.leave("suite", false);
m.write();
"""
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="jest", LESSTESTS_FILE="")
    before = time.time_ns()
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, env=env)
    after = time.time_ns()
    join = SuiteJoin.read(marks)
    skipped, first, second, retry = join.marks
    assert before <= skipped.start_ns == skipped.end_ns == first.start_ns < retry.end_ns <= after
    assert first.test == retry.test == "jest#a%20b.ts/outer%2Fname/nested/line%0A%23%26%3C%3E%22@1"
    assert second.test == first.test[:-1] + "2"
    assert [mark.outcome for mark in join.marks] == ["skipped", "failed", "passed", "passed"]


def test_repair_can_select_one_duplicate_and_read_its_final_outcome(node: str, tmp_path: Path) -> None:
    # Mimic the Jest event stream without installing any npm packages.
    modules = tmp_path / "node_modules"
    (modules / "jest-environment-node").mkdir(parents=True)
    (modules / "jest-environment-node/index.js").write_text("exports.TestEnvironment = class {};")
    (modules / "jest/bin").mkdir(parents=True)
    (modules / "jest/bin/jest.js").write_text(r"""
const Environment = require(process.argv.find(arg => arg.startsWith("--env=")).slice(6));
const env = new Environment({}, { testPath: "api.test.js" });
const tests = [{ name: "same" }, { name: "same" }, { name: "missing" }];
const rootDescribeBlock = { children: tests };
const emit = (name, test) =>
  env.handleTestEvent({ name, test, describeBlock: rootDescribeBlock }, { rootDescribeBlock });
emit("run_start");
emit("run_describe_start");
if (tests[0].mode !== "skip") throw Error("The unpicked duplicate would run");
for (const test of tests.slice(0, 2)) {
  if (test.mode === "skip") emit("test_skip", test);
  else {
    emit("test_started", test);
    test.errors = ["failed"];
    emit("test_done", test);
    if (process.argv.includes("retry")) {
      emit("test_started", test);
      test.errors = [];
      emit("test_done", test);
    }
  }
}
emit("run_describe_finish");
emit("run_finish");
""")
    command = shlex.join([node, str(Watch.plugin_folder() / "run.cjs"), "jest"]) + " --file {file} --report {report}"
    runner = CommandRunner(command, tmp_path / "saved runs", JUnitIds(), cwd=tmp_path)
    test = "jest#api.test.js/same@2"
    assert runner([test]) == {test}
    runner.command += " -- retry"
    assert runner([test]) == set()
    assert runner(["jest#api.test.js/unknown@1"]) is None
