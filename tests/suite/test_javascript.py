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


def test_worker_uses_the_proxy_clock_even_with_a_late_time_origin(node: str) -> None:
    script = r"""
const assert = require("node:assert/strict");
const { performance } = require("node:perf_hooks");
let elapsed = 0, shift = 0, paused = false;
const epoch = 1700000000000;
Object.defineProperty(performance, "timeOrigin", { value: epoch + 2 });
Object.defineProperty(performance, "now", { value: () => (elapsed += 10000) / 1e6 });
Date.now = () => {
  if (!paused && elapsed >= 1000000) {
    paused = true;
    elapsed += 700000;
  }
  return epoch + shift + Math.floor(elapsed / 1e6);
};
require("node:vm").runInNewContext = () => Date.now;
const Marks = require(process.argv[1]);
const marks = new Marks();
const wall = () => (epoch + shift) * 1e6 + elapsed;
let last = 0;
for (let i = 0; i < 10; i++) {
  const delta = i === 3 ? 4 : i === 6 ? -2 : 0;
  shift += delta;
  marks.select(i, "api.js", [String(i)]);
  marks.start(i);
  const start = marks.starts.get(i);
  assert.ok(Math.abs(start - wall()) < 40000, "start must match the proxy wall clock");
  assert.ok(start >= last);
  elapsed += 250000;
  marks.end(i, "passed");
  last = marks.rows.at(-1).end_ns;
  assert.ok(last >= start && Math.abs(last - wall()) < 40000);
}
assert.ok(paused);
shift -= 100;
assert.throws(() => marks.start(11), /clock moved backwards/);
"""
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, timeout=5)


def test_worker_retries_a_slow_clock_sample(node: str) -> None:
    script = r"""
const assert = require("node:assert/strict");
let elapsed = 0;
const { performance } = require("node:perf_hooks");
Object.defineProperty(performance, "now", { value: () => elapsed += elapsed < 20 ? 2 : 0.01 });
require("node:vm").runInNewContext = () => () => Math.floor(elapsed);
const Marks = require(process.argv[1]);
const marks = new Marks();
marks.start("test");
assert.ok(Math.abs(marks.starts.get("test") / 1e6 - elapsed) < 0.04);
"""
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, timeout=5)


def test_worker_rejects_an_unmeasurable_clock_after_tests_run(node: str, tmp_path: Path) -> None:
    jest = tmp_path / "node_modules/jest/bin/jest.js"
    jest.parent.mkdir(parents=True)
    jest.write_text(r"""
const fs = require("node:fs");
let elapsed = 0;
const { performance } = require("node:perf_hooks");
Object.defineProperty(performance, "now", { value: () => elapsed += 2 });
require("node:vm").runInNewContext = () => () => elapsed;
const Marks = require(require("node:path").join(process.argv.find(arg => arg.startsWith("--env=")).slice(6),
  "..", "marks.cjs"));
const marks = new Marks();
marks.select(1, "api.js", ["test"]);
marks.start(1);
fs.writeFileSync("ran", "yes");
marks.end(1, "passed");
marks.write();
fs.writeFileSync("finished", "yes");
""")
    marks = tmp_path / "marks.jsonl"
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "jest", "--marks", str(marks)]
    attempt = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=5)
    assert (tmp_path / "ran").read_text() == (tmp_path / "finished").read_text() == "yes"
    assert attempt.returncode == 1 and b"clock" in attempt.stderr
    with pytest.raises((OSError, ValueError)):
        SuiteJoin.read(marks)


def test_worker_ignores_fake_timers_installed_before_the_reporter(node: str) -> None:
    script = r"""
const assert = require("node:assert/strict");
const real = Date.now;
Date.now = () => 0;
process.hrtime.bigint = () => 0n;
const Marks = require(process.argv[1]);
const marks = new Marks();
const before = real();
marks.start("sender");
const start = marks.starts.get("sender");
assert.ok(start >= before * 1e6 && start < (real() + 1) * 1e6);
"""
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, timeout=5)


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


def test_vitest_runtime_skip_ends_before_next_test_or_suite_cleanup(node: str, tmp_path: Path) -> None:
    for source in ("marks.cjs", "vitest.mjs"):
        shutil.copy(Watch.plugin_folder() / source, tmp_path)
    package = tmp_path / "node_modules/vitest"
    package.mkdir(parents=True)
    (package / "index.js").write_text("""
exports.TestRunner = class {
  onBeforeRunSuite() {}
  onBeforeRunTask() {}
  onAfterRunTask() {}
  onAfterRunSuite() {}
  onAfterRunFiles() {}
};
""")
    script = """
import Runner from "./vitest.mjs";
const runner = new Runner();
const file = { filepath: "api.js", tasks: [], result: {} };
file.tasks = ["first", "real", "last"].map(name => ({ name, file, mode: "run", type: "test" }));
runner.onCollected([file]);
await runner.onBeforeRunSuite(file);
for (const test of file.tasks) {
  await runner.onBeforeRunTask(test);
  // Vitest returns before onAfterRunTask when the test calls context.skip().
  if (test.name !== "real") test.result = { state: "skip", pending: true };
  else {
    test.result = { state: "pass" };
    runner.onAfterRunTask(test);
  }
}
await runner.onAfterRunSuite(file);
runner.onAfterRunFiles();
"""
    marks = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="vitest", LESSTESTS_FILE="")
    subprocess.run([node, "--input-type=module", "-e", script], cwd=tmp_path, env=env, check=True)
    first, real, last = SuiteJoin.read(marks).marks
    assert [first.outcome, real.outcome, last.outcome] == ["skipped", "passed", "skipped"]
    assert first.start_ns < first.end_ns <= real.start_ns < real.end_ns <= last.start_ns < last.end_ns


def test_vitest_reports_a_separate_window_for_a_retry(node: str, tmp_path: Path) -> None:
    for source in ("marks.cjs", "vitest.mjs"):
        shutil.copy(Watch.plugin_folder() / source, tmp_path)
    package = tmp_path / "node_modules/vitest"
    package.mkdir(parents=True)
    (package / "index.js").write_text("""
exports.TestRunner = class {
  onBeforeRunSuite() {}
  onBeforeRunTask() {}
  onBeforeTryTask(test) {test.tries = (test.tries || 0) + 1;}
  onAfterRunTask() {}
  onAfterRunSuite() {}
  onAfterRunFiles() {}
};
""")
    script = """
import Runner from "./vitest.mjs";
const runner = new Runner();
const file = { filepath: "api.js", tasks: [], result: {} };
file.tasks = ["first", "real", "last"].map(name => ({ name, file, mode: "run", type: "test" }));
runner.onCollected([file]);
await runner.onBeforeRunSuite(file);
for (const test of file.tasks) {
  await runner.onBeforeRunTask(test);
  // Vitest returns before onAfterRunTask when the test calls context.skip().
  if (test.name !== "real") test.result = { state: "skip", pending: true };
  else {
    await runner.onBeforeTryTask(test, {retry:0});
    await runner.onBeforeTryTask(test, {retry:1});
    if (test.tries !== 2) throw Error("base hook was skipped");
    test.result = { state: "pass" };
    runner.onAfterRunTask(test);
  }
}
await runner.onAfterRunSuite(file);
runner.onAfterRunFiles();
"""
    marks = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="vitest", LESSTESTS_FILE="")
    subprocess.run([node, "--input-type=module", "-e", script], cwd=tmp_path, env=env, check=True)
    join = SuiteJoin.read(marks)
    first, failed, passed, last = join.marks
    assert [first.outcome, failed.outcome, passed.outcome, last.outcome] == ["skipped", "failed", "passed", "skipped"]
    assert failed.test == passed.test
    assert join.owner(failed.start_ns) is None
    assert join.owner(passed.start_ns) == passed.test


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


def test_failed_retry_cannot_hide_a_runner_error(node: str, tmp_path: Path) -> None:
    jest = tmp_path / "node_modules/jest/bin/jest.js"
    jest.parent.mkdir(parents=True)
    jest.write_text(r"""
const fs = require("node:fs");
const row = { test: "jest#file/test@1", start_ns: 1, end_ns: 1 };
for (const outcome of ["failed", process.argv.includes("retry") ? "passed" : "failed"]) {
  fs.appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify({ ...row, outcome }) + "\n");
}
process.exitCode = 1;
""")
    marks = tmp_path / "marks.jsonl"
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "jest", "--marks", str(marks)]
    failed = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=5)
    assert failed.returncode == 1 and SuiteJoin.read(marks).marks[-1].outcome == "failed"
    retry = subprocess.run([*command, "--", "retry"], cwd=tmp_path, capture_output=True, timeout=5)
    assert retry.returncode == 1 and b"outside a test" in retry.stderr
    with pytest.raises((OSError, ValueError)):
        SuiteJoin.read(marks)
