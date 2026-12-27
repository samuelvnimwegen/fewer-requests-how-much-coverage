import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from request_owners import RequestOwners

from lesstests import cli
from lesstests.repair.runner import CommandRunner, JUnitIds
from lesstests.suite.watch import SuiteJoin, Watch


@pytest.mark.parametrize("runner", ["jest", "vitest", "mocha", "playwright", "node"])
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
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, timeout=60)


@pytest.mark.parametrize("busy", [20, 500])
def test_worker_retries_a_slow_clock_sample(node: str, busy: int) -> None:
    script = r"""
const assert = require("node:assert/strict");
let elapsed = 0;
const { performance } = require("node:perf_hooks");
Object.defineProperty(performance, "now", { value: () => elapsed += elapsed < Number(process.argv[2]) ? 2 : 0.01 });
require("node:vm").runInNewContext = () => () => Math.floor(elapsed);
const Marks = require(process.argv[1]);
const marks = new Marks();
marks.start("test");
assert.ok(Math.abs(marks.starts.get("test") / 1e6 - elapsed) < 0.04);
"""
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs", str(busy)], check=True, timeout=60)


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
const report = process.argv.find(arg => arg.startsWith("--outputFile="));
if (report) fs.writeFileSync(report.slice(13), JSON.stringify({testResults: [{name: "api.js"}]}));
""")
    marks = tmp_path / "marks.jsonl"
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "jest", "--marks", str(marks)]
    attempt = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=60)
    assert (tmp_path / "ran").read_text() == (tmp_path / "finished").read_text() == "yes"
    assert attempt.returncode == 1 and b"clock" in attempt.stderr
    with pytest.raises(ValueError, match="clock"):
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
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, timeout=60)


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
    (tmp_path / "a b.ts").write_text("test")
    env = dict(
        os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="jest", LESSTESTS_FILE="", LESSTESTS_SOURCES="1"
    )
    before = time.time_ns()
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], check=True, env=env, cwd=tmp_path)
    after = time.time_ns()
    join = SuiteJoin.read(marks)
    skipped, first, second, retry = join.marks
    assert before <= skipped.start_ns == skipped.end_ns == first.start_ns < retry.end_ns <= after
    assert first.test == retry.test == "jest#a%20b.ts/outer%2Fname/nested/line%0A%23%26%3C%3E%22@1"
    assert second.test == first.test[:-1] + "2"
    assert second.source
    assert first.source is None and retry.source is None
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
    assert RequestOwners.at(join, tmp_path, failed.start_ns, passed.start_ns) == [None, passed.test]


def test_repair_can_select_one_duplicate_and_read_its_final_outcome(
    node: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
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
if (process.argv.includes("cleanup")) {
  env.handleTestEvent({ name: "hook_failure", hook: { type: "afterAll", parent: rootDescribeBlock } }, {});
}
emit("run_describe_finish");
emit("run_finish");
""")
    command = shlex.join([node, str(Watch.plugin_folder() / "run.cjs"), "jest"]) + " --file {file} --report {report}"
    runner = CommandRunner(command, tmp_path / "saved runs", JUnitIds(), cwd=tmp_path)
    test = "jest#api.test.js/same@2"
    assert runner([test]) == {test}
    runner.command += " -- retry"
    assert runner([test]) == {test}
    assert "passed only after a retry" in capsys.readouterr().err
    runner.retried = [test]
    assert runner([test]) == set()
    assert "needed a retry, as in the full run" in capsys.readouterr().err

    # A cleanup that fails belongs to the last test that ran.
    runner.command += " cleanup"
    assert runner([test]) == {test}
    assert runner(["jest#api.test.js/unknown@1"]) is None


@pytest.mark.parametrize(
    "module",
    ["module.exports = class {};", "exports.TestEnvironment = class {};"],
    ids=["27", "28"],
)
def test_older_jest_versions_give_each_request_an_owner(node: str, tmp_path: Path, module: str) -> None:
    """Requirement: Jest 27 exports the class itself and Jest before 29.6 sends no test_started event."""
    (tmp_path / "node_modules/jest-environment-node").mkdir(parents=True)
    (tmp_path / "node_modules/jest-environment-node/index.js").write_text(module)
    script = """
const Environment = require(process.argv[1]);
const env = new Environment({}, { testPath: "api.test.js" });
const tests = [{ name: "ran", errors: [] }, { name: "left", mode: "skip" }];
const rootDescribeBlock = { children: tests };
const emit = (name, test) =>
  env.handleTestEvent({ name, test, describeBlock: rootDescribeBlock }, { rootDescribeBlock });
emit("run_start");
for (const test of tests) {
  emit("test_start", test);
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 30);
  emit(test.mode === "skip" ? "test_skip" : "test_done", test);
}
emit("run_finish");
"""
    marks = tmp_path / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="jest", LESSTESTS_FILE="")
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "jest.cjs"], cwd=tmp_path, check=True, env=env)
    ran, left = SuiteJoin.read(marks).marks
    assert ran.end_ns - ran.start_ns > 20_000_000 and ran.outcome == "passed"
    assert left.start_ns == left.end_ns and left.outcome == "skipped"


def test_jest_27_does_not_call_a_concurrent_body_while_loading(node: str, tmp_path: Path) -> None:
    """Requirement: Jest 27 calls these bodies before any test starts, so another test would own the requests."""
    (tmp_path / "node_modules/jest-environment-node").mkdir(parents=True)
    (tmp_path / "node_modules/jest-environment-node/index.js").write_text("module.exports = class {};")
    script = """
const assert = require("node:assert");
const called = [], tests = [];
const test = (name, fn, timeout) => tests.push({ name, fn, timeout });
test.only = (name, fn) => tests.push({ name, fn, only: true });
const early = add => (name, fn, timeout) => { const answer = fn(); add(name, () => answer, timeout); };
test.concurrent = Object.assign(early(test), { skip: "skip", each: "each" });
test.concurrent.only = Object.assign(early(test.only), { each: "only each" });

const Environment = require(process.argv[1]);
const env = new Environment({}, { testPath: "api.test.js" });
env.handleTestEvent({ name: "setup", runtimeGlobals: { test } }, {});
test.concurrent("one", () => called.push("one"), 50);
test.concurrent.only("two", () => called.push("two"));
assert.deepEqual(called, []);
for (const { fn } of tests) fn();
assert.deepEqual(called, ["one", "two"]);
assert.ok(tests[0].timeout === 50 && tests[1].only);
const { concurrent } = test;
assert.deepEqual([concurrent.skip, concurrent.each, concurrent.only.each], ["skip", "each", "only each"]);
"""
    env = dict(os.environ, LESSTESTS_RUNNER="jest", LESSTESTS_FILE="")
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "jest.cjs"], cwd=tmp_path, check=True, env=env)


@pytest.mark.parametrize(
    ("version", "refused"), [("20.20.2", True), ("22.11.0", True), ("23.1.0", True), ("22.12.0", False)]
)
def test_an_old_node_version_cannot_record_in_process(node: str, tmp_path: Path, version: str, refused: bool) -> None:
    """Requirement: Node before 22.12 has no event for a new request, so every request would be missing."""
    (tmp_path / "old.cjs").write_text(
        f"Object.defineProperty(process, 'versions', {{ value: {{ ...process.versions, node: '{version}' }} }});"
    )
    (tmp_path / "node_modules/mocha/bin").mkdir(parents=True)
    (tmp_path / "node_modules/mocha/bin/mocha.js").write_text("console.log('runner started')")
    command = [node, "--require", "./old.cjs", str(Watch.plugin_folder() / "run.cjs"), "mocha", "--in-process", "run"]
    done = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert ("Use Node 22.12 or newer" in done.stderr) == refused
    assert ("runner started" in done.stdout) != refused and (tmp_path / "run").exists() != refused


def _reporter(node: str, folder: Path, runner: str, script: str) -> SuiteJoin:
    marks = folder / "marks.jsonl"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER=runner, LESSTESTS_FILE="")
    subprocess.run([node, "-e", script, Watch.plugin_folder() / f"{runner}.cjs"], check=True, env=env)
    return SuiteJoin.read(marks)


def test_mocha_cleanup_failure_stays_with_last_active_test(node: str, tmp_path: Path) -> None:
    script = """
const runner = new (require("node:events").EventEmitter)();
const test = { file: "api.js", titlePath: () => ["active"], retriedTest: () => null };
const skip = { ...test, titlePath: () => ["skip"] };
const inside = { ...test, titlePath: () => ["inside"] };
const suite = runner.suite = { tests: [inside, test, skip], suites: [] };
new (require(process.argv[1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
runner.emit("test", inside);
runner.emit("pending", inside); // The test calls this.skip().
runner.emit("test end", inside);
runner.emit("test", test);
runner.emit("pass", test);
runner.emit("test end", test);
runner.emit("pending", skip);
runner.emit("fail", { type: "hook", parent: suite, fullTitle: () => "after" }, Error("cleanup"));
runner.emit("suite end", suite);
runner.emit("end");
"""
    inside, active, skipped = _reporter(node, tmp_path, "mocha", script).marks
    assert (inside.outcome, active.outcome, skipped.outcome) == ("skipped", "failed", "skipped")
    assert active.end_ns == skipped.start_ns


def test_playwright_uses_worker_steps_and_bounds_rounding_by_next_start(node: str, tmp_path: Path) -> None:
    script = r"""
const reporter = new (require(process.argv[1]))();
const test = { id: "native-id", location: { file: "api.ts" }, titlePath: () => ["", "", "api.ts", "case\n#"] };
reporter.onTestEnd(test, { status: "failed", startTime: new Date(100), duration: 2,
  steps: [{ startTime: new Date(108), duration: 5 }] });
reporter.onTestEnd(test, { status: "passed", startTime: new Date(113), duration: 1,
  steps: [{ startTime: new Date(121), duration: 3 }] });
reporter.onEnd();
"""
    join = _reporter(node, tmp_path, "playwright", script)
    first, retry = join.marks
    assert first.test == retry.test
    assert first.test.endswith("/case%0A%23@native-id")
    assert (first.outcome, retry.outcome) == ("failed", "passed")
    assert first.start_ns == 100_000_000
    assert first.end_ns == retry.start_ns == 113_000_000
    assert RequestOwners.at(join, tmp_path, 124_999_999) == [retry.test]


def test_playwright_shared_cleanup_can_arrive_with_a_trailing_skip(node: str, tmp_path: Path) -> None:
    script = """
const reporter = new (require(process.argv[1]))();
const test = { id: "one", location: { file: "api.ts" }, titlePath: () => ["", "", "api.ts", "case"] };
reporter.onTestEnd(test, { status: "passed", startTime: new Date(100), duration: 2, steps: [] });
reporter.onTestEnd({ ...test, id: "two" }, { status: "skipped", startTime: new Date(103), duration: 0, steps: [] });
reporter.onTestEnd({ ...test, id: "three" }, { status: "skipped", startTime: new Date(104), duration: 0,
  steps: [{ title: "After Hooks", startTime: new Date(105), duration: 8 }] });
reporter.onTestEnd({ ...test, id: "four" }, { status: "passed", startTime: new Date(113), duration: 4, steps: [] });
reporter.onEnd();
"""
    join = _reporter(node, tmp_path, "playwright", script)
    assert RequestOwners.at(join, tmp_path, 110_000_000) == [join.marks[0].test]
    assert [mark.outcome for mark in join.marks] == ["passed", "skipped", "skipped", "passed"]


def test_playwright_selects_exact_runner_ids_without_title_patterns(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/@playwright/test"
    package.mkdir(parents=True)
    (package / "cli.js").write_text(r"""
const fs = require("node:fs");
const args = process.argv.slice(2);
if (args[0] !== "test" || !args.includes("--workers=1") || !args.includes("--last-failed")) throw Error("flags");
const path = args[args.indexOf("--last-failed-file") + 1];
const { failedTests } = JSON.parse(fs.readFileSync(path, "utf8"));
if (failedTests.join() !== "selected-id") throw Error("wrong test list");
const Reporter = require(args.find(arg => arg.startsWith("--reporter=")).split(",")[1]);
const reporter = new Reporter();
const test = { id: failedTests[0], location: { file: "api.ts" }, titlePath: () => ["", "", "api.ts", "case\n#"] };
reporter.onTestEnd(test, { status: "skipped", startTime: new Date(100), duration: 0, steps: [] });
reporter.onEnd();
""")
    command = (
        shlex.join([node, str(Watch.plugin_folder() / "run.cjs"), "playwright"]) + " --file {file} --report {report}"
    )
    runner = CommandRunner(command, tmp_path / "saved runs", JUnitIds(), cwd=tmp_path)
    test = "playwright#api.ts/case%0A%23@selected-id"
    assert runner([test]) == {test}


def test_an_old_playwright_names_the_version_that_can_rerun_a_list(node: str, tmp_path: Path) -> None:
    """Requirement: Playwright before 1.61 has no --last-failed-file and stops before any test."""
    package = tmp_path / "node_modules/@playwright/test"
    package.mkdir(parents=True)
    (package / "cli.js").write_text("console.error(\"unknown option '--last-failed-file'\"); process.exit(1);")
    (tmp_path / "pick").write_text("playwright#api.ts/case@id\n")
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "playwright", "--file", "pick", "--report", "out.xml"]
    done = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert done.returncode == 1 and "Playwright 1.61 or newer" in done.stderr
    assert not (tmp_path / "out.xml").exists()


def test_local_http_tracks_the_sender_and_preserves_binary_streams(node: str, tmp_path: Path) -> None:
    version = subprocess.check_output([node, "-p", "process.versions.node"], text=True)
    if tuple(map(int, version.split(".")[:2])) < (22, 23):
        pytest.skip("Needs Node with HTTP creation events")
    script = r"""
const http = require("node:http");
const assert = require("node:assert/strict");
const Marks = require(process.argv[1]);
const m = new Marks();
const data = Buffer.alloc(125000, 255);
const bytes = async stream => {
  const chunks = [];
  for await (const chunk of stream) chunks.push(chunk);
  return Buffer.concat(chunks);
};
const server = http.createServer(async (req, res) => {
  if (req.url === "/internal") return res.end("ignore");
  if (req.url === "/reject") return res.writeHead(415).end();
  if (req.url === "/abort") { await bytes(req); return res.destroy(); }
  if (req.method === "HEAD") return res.end("not sent");
  const body = await bytes(req);
  await (await fetch(url + "/internal")).text();
  await new Promise(resolve => http.get(url + "/internal", r => r.resume().on("end", resolve)));
  assert.deepEqual(body, data);
  res.writeHead(201);
  res.write(body.subarray(0, 100000));
  res.end(body.subarray(100000));
});
let url;
server.listen(0, "127.0.0.1", async () => {
  url = "http://127.0.0.1:" + server.address().port;
  m.select(1, "api.js", ["one"]);
  m.select(2, "api.js", ["two"]);
  m.start(1);
  const answer = new Promise(resolve => {
    const req = http.request(url + "/a?b=%2F", {method:"POST"}, resolve);
    req.write(data.subarray(0, 1));
    req.end(data.subarray(1));
  });
  m.end(1, "passed");
  m.start(2);
  assert.deepEqual(await bytes(await answer), data);
  assert.equal((await fetch(url + "/b", {method:"HEAD"})).status, 200);
  await new Promise(resolve => {
    const req = http.request(url + "/reject", {method:"POST"}, r => r.resume().on("end", resolve));
    req.end("ff", "hex");
  });
  await assert.rejects(fetch(url + "/abort", {method:"POST", body:"sent"}));
  m.end(2, "passed");
  m.write();
  server.close();
});
"""
    env = dict(
        os.environ,
        LESSTESTS_MARKS=str(tmp_path / "marks.jsonl"),
        LESSTESTS_EXCHANGES=str(tmp_path / "exchanges.jsonl"),
        LESSTESTS_RUNNER="mocha",
        LESSTESTS_FILE="",
    )
    subprocess.run([node, "-e", script, Watch.plugin_folder() / "marks.cjs"], env=env, check=True, timeout=15)
    join = SuiteJoin.read(tmp_path / "marks.jsonl")
    recording = join.run_folder(tmp_path)
    assert join.unanswered == 1
    first, second, rejected, aborted = recording.calls
    assert (aborted.method, aborted.target, aborted.status) == ("POST", "/abort", None)
    assert aborted.request_body == b"sent"
    assert (rejected.status, rejected.request_body) == (415, b"\xff")
    assert (first.test, first.target, first.status) == ("mocha#api.js/one@1", "/a?b=%2F", 201)
    assert first.request_body == first.answer_body == b"\xff" * 125000
    assert (second.test, second.method, second.answer_body) == ("mocha#api.js/two@1", "HEAD", b"")


def test_direct_runner_sees_injected_calls_once_and_leaves_existing_files(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text(r"""
const runner = new (require("node:events").EventEmitter)();
const test = {file: "api.js", titlePath: () => ["case"], retriedTest: () => null};
const suite = runner.suite = { tests: [test], suites: [] };
const dc = require("node:diagnostics_channel");
require(process.argv[process.argv.indexOf("--require") + 1]);
let handler;
const fastify = {
  addHook(name, fn) { handler = fn; },
  inject(options, callback) {
    const request = { method: "POST", url: options, isLightMyRequest: true, _lightMyRequest: { payload: "hi" } };
    const response = new (require("node:events").EventEmitter)();
    Object.assign(response, { write() {}, statusCode: 202, _hasBody: true });
    dc.channel("http.server.response.created").publish({ request, response });
    handler({raw: request}, null, () => {
      if (options === "/test") fastify.inject("/internal", () => {});
      response.write("one");
      response.write(Buffer.from("two"));
      response.emit("finish");
      response.emit("close");
      process.nextTick(callback);
    });
  }
};
dc.channel("fastify.initialization").publish({fastify});
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
runner.emit("test", test);
fastify.inject("/test", () => fastify.inject("/again", () => {
  runner.emit("pass", test);
  runner.emit("suite end", suite);
  runner.emit("end");
}));
""")
    command = [node, Watch.plugin_folder() / "run.cjs", "mocha", "--in-process", "run"]
    subprocess.run(command, cwd=tmp_path, check=True)
    folder = tmp_path / "run"
    if os.name == "posix":
        for path in (folder / "marks.jsonl", folder / "exchanges.jsonl"):
            assert path.stat().st_mode & 0o077 == 0
    assert subprocess.run(command, cwd=tmp_path, capture_output=True).returncode
    recording = SuiteJoin.read(folder / "marks.jsonl").run_folder(folder)
    assert [call.target for call in recording.calls] == ["/test", "/again"]
    assert all(call.request_body == b"hi" and call.answer_body == b"onetwo" for call in recording.calls)


def _node_test(node: str) -> list[str]:
    if subprocess.run([node, "-e", "process.exit(+!require('node:module').registerHooks)"]).returncode:
        pytest.skip("Node lacks module hooks")
    return [node, str(Watch.plugin_folder() / "run.cjs"), "node"]


def test_node_subtests_have_exact_ids_during_repair(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.mjs").write_text(r"""
import test, { describe, it, afterEach } from "node:test";
import { appendFileSync } from "node:fs";
afterEach(() => appendFileSync("ran", "h"));
describe("a/b", () => {
  it("same", () => appendFileSync("ran", "a"));
  it("same", () => appendFileSync("ran", "b"));
});
await test("parent", async t => {
  await t.test("x\n#", () => appendFileSync("ran", "c"));
  await t.test("x\n#", () => { throw Error("red"); });
  await t.test("skip", { skip: true }, () => { throw Error("skipped"); });
});
""")
    marks = tmp_path / "marks.jsonl"
    result = subprocess.run([*command, "--marks", marks, "--", "api.mjs"], cwd=tmp_path, stderr=subprocess.PIPE)
    assert result.returncode == 1
    assert b"the recording is complete" in result.stderr
    rows = SuiteJoin.read(marks).marks
    assert [row.outcome for row in rows] == ["passed", "passed", "passed", "failed", "skipped"]
    assert len({row.test for row in rows}) == 5
    assert all(a.end_ns <= b.start_ns for a, b in zip(rows, rows[1:], strict=False))
    assert "a%2Fb" in rows[0].test and "x%0A%23" in rows[2].test
    (tmp_path / "ran").unlink()
    run = shlex.join(command) + " --file {file} --report {report} -- api.mjs"
    runner = CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path)
    assert runner([rows[1].test, rows[3].test]) == {rows[3].test}
    assert (tmp_path / "ran").read_text() == "bhhh"
    assert runner(["node#missing"]) is None


def test_node_in_process_uses_worker_times_and_one_file_at_a_time(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    for name in ("a", "b"):
        (tmp_path / f"{name}.cjs").write_text("""
const test = require("node:test");
const server = require("node:http").createServer((req, res) => res.end());
test.before(() => new Promise(resolve => server.listen(0, "127.0.0.1", resolve)));
const call = route => fetch("http://127.0.0.1:" + server.address().port + "/" + route);
test.beforeEach(() => call("before"));
test("read", () => call("body"));
test.afterEach(() => call("after"));
test.after(() => server.close());
""")
    folder = tmp_path / "run"
    subprocess.run([*command, "--in-process", folder, "--", "a.cjs", "b.cjs"], cwd=tmp_path, check=True)
    join = SuiteJoin.read(folder / "marks.jsonl")
    one, two = join.marks
    assert one.test != two.test
    calls = join.run_folder(folder).calls
    assert [call.test for call in calls] == [one.test] * 3 + [two.test] * 3
    assert join.unowned == 0


def test_node_in_process_records_a_websocket(node: str, tmp_path: Path) -> None:
    """Requirement: A server that answers on the raw socket still leaves one row per request."""
    (tmp_path / "api.cjs").write_text(r"""
const test = require("node:test"), assert = require("node:assert/strict");
const http = require("node:http"), { createHash } = require("node:crypto");
const inner = () => new Promise(done => http.get(url("/inner"), res => res.resume().on("end", done)));
const server = http.createServer((req, res) => res.end("ok"));
const url = path => "http://127.0.0.1:" + server.address().port + path;
server.on("upgrade", async (req, socket) => {
  if (req.url === "/gone") return socket.destroy();
  if (req.url === "/refused") return socket.end("HTTP/1.1 401 Unauthorized\r\nContent-Length: 2\r\n\r\nno");
  if (req.url === "/ws") await inner();
  const key = req.headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
  socket.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n");
  const accept = createHash("sha1").update(key).digest("base64");
  socket.write("Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept);
  socket.write("\r\n\r\n");
  socket.write(Buffer.from([0x81, 2, 0x68, 0x69]));
  socket.on("error", () => {}).on("data", () => socket.end());
});
test.before(() => new Promise(done => server.listen(0, "127.0.0.1", done)));
test.after(() => { server.close(); server.closeAllConnections(); });
const ask = path => new Promise(done => {
  const headers = { Connection: "Upgrade", Upgrade: "websocket", "Sec-WebSocket-Key": "a" };
  const req = http.get(url(path), { headers });
  req.on("upgrade", (res, socket) => { socket.on("close", () => done(res.statusCode)).end("bye"); });
  req.on("response", res => res.resume().on("end", () => done(res.statusCode)));
  req.on("error", () => done(0));
});
test("http client", async () => {
  await fetch(url("/pets"));
  assert.equal(await ask("/ws"), 101);
});
test("built in client", async () => {
  const socket = new WebSocket(url("/chat").replace("http", "ws"));
  const first = new Promise((done, fail) => { socket.onmessage = e => done(e.data); socket.onerror = fail; });
  assert.equal(await first, "hi");
  socket.close();
});
test("refusals", async () => assert.deepEqual([await ask("/refused"), await ask("/gone")], [401, 0]));
""")
    folder = tmp_path / "run"
    subprocess.run([*_node_test(node), "--in-process", folder, "--", "api.cjs"], cwd=tmp_path, check=True, timeout=60)
    join = SuiteJoin.read(folder / "marks.jsonl")
    calls = [(call.target, call.status, call.answer_body) for call in join.run_folder(folder).calls]
    assert calls == [
        ("/pets", 200, b"ok"),
        ("/ws", 101, b""),
        ("/chat", 101, b""),
        ("/refused", 401, b"no"),
        ("/gone", None, b""),
    ]


def test_node_in_process_sees_requests_written_to_a_plain_socket(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "raw.cjs").write_text(r"""
const test = require("node:test");
const http = require("node:http");
const net = require("node:net");
const agent = new http.Agent({ keepAlive: true, maxSockets: 1 });
const get = path => new Promise(resolve =>
  http.get({ port: server.address().port, path, agent }, r => r.resume().on("end", resolve)));
const raw = text => new Promise(resolve =>
  net.connect(server.address().port).on("close", resolve).on("data", () => {}).end(text));
const server = http.createServer(async (req, res) => {
  for await (const chunk of req);
  if (req.url === "/two") {
    await raw("GET /inner-raw HTTP/1.1\r\nHost: a\r\n\r\n");
    await get("/inner");
  }
  res.end("ok");
});
test.before(() => new Promise(resolve => server.listen(0, "127.0.0.1", resolve)));
test("one", async () => {
  await raw("PUT /a HTTP/1.1\r\nHost: a\r\nContent-Length: 2\r\n\r\nhi" + "GET /b HTTP/1.1\r\nHost: a\r\n\r\n");
  // The app sends its own call on this connection later.
  await get("/c");
});
test("two", () => fetch("http://127.0.0.1:" + server.address().port + "/two"));
test.after(() => { agent.destroy(); server.close(); });
""")
    subprocess.run([*command, "--in-process", "run", "--", "raw.cjs"], cwd=tmp_path, check=True, timeout=30)
    folder = tmp_path / "run"
    calls = SuiteJoin.read(folder / "marks.jsonl").run_folder(folder).calls
    assert [(call.test.split("/")[-1], call.target) for call in calls] == [
        ("one@1", "/a"),
        ("one@1", "/b"),
        ("one@1", "/c"),
        ("two@1", "/two"),
    ]
    assert calls[0].request_body == b"hi" and calls[0].status == 200


def test_node_in_process_sees_a_websocket_opened_on_a_plain_socket(node: str, tmp_path: Path) -> None:
    """Requirement: A WebSocket client of the project's own must not leave a test without its call."""
    (tmp_path / "raw.cjs").write_text(r"""
const test = require("node:test"), http = require("node:http"), net = require("node:net");
const server = http.createServer((req, res) => res.end("ok"));
const raw = path => new Promise(done => net.connect(server.address().port).on("close", done).on("data", () => {}).end(
  "GET " + path + " HTTP/1.1\r\nHost: a\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n"));
server.on("upgrade", async (req, socket) => {
  if (req.url === "/chat") await raw("/inner");
  socket.end("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n");
});
test.before(() => new Promise(done => server.listen(0, "127.0.0.1", done)));
test.after(() => server.close());
test("chat", () => raw("/chat"));
""")
    folder = tmp_path / "run"
    subprocess.run([*_node_test(node), "--in-process", folder, "--", "raw.cjs"], cwd=tmp_path, check=True, timeout=30)
    calls = SuiteJoin.read(folder / "marks.jsonl").run_folder(folder).calls
    assert [(call.test, call.target, call.status) for call in calls] == [("node#raw.cjs/chat@1", "/chat", 101)]


def test_node_refuses_concurrent_tests(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "bad.cjs").write_text('require("node:test")("bad", {concurrency: true}, () => {});')
    result = subprocess.run(
        [*command, "--marks", "marks.jsonl", "--", "bad.cjs"], cwd=tmp_path, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "concurrency" in result.stderr


def test_node_refuses_a_test_made_in_a_hook(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "late.cjs").write_text("""
const { describe, it, before } = require("node:test");
describe("suite", () => {
  before(() => { it("late", () => {}); });
  it("fixed", () => {});
});
""")
    result = subprocess.run(
        [*command, "--marks", "marks.jsonl", "--", "late.cjs"], cwd=tmp_path, capture_output=True, text=True
    )
    assert result.returncode == 1
    assert 'node:test did not report "late"' in result.stderr
    assert (tmp_path / "marks.jsonl.status").read_text() == "started\n"


def test_node_file_cleanup_cannot_leave_a_green_report(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text("""
const test = require("node:test");
test("passed", () => {});
test.after(() => { throw Error("cleanup failed"); });
""")
    marks = tmp_path / "marks.jsonl"
    assert subprocess.run([*command, "--marks", marks, "--", "api.cjs"], cwd=tmp_path).returncode
    (row,) = SuiteJoin.read(marks).marks
    assert row.outcome == "failed"
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    assert CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path)([row.test]) == {row.test}

    # A file can also report trouble that belongs to no test.
    (tmp_path / "api.cjs").write_text('require("node:test")("passed", () => { process.exitCode = 1; });')
    result = subprocess.run([*command, "--marks", marks, "--", "api.cjs"], cwd=tmp_path, capture_output=True)
    assert result.returncode and b"failed outside a test" in result.stderr


OPEN_CONNECTION = """
const { test, describe, it, after } = require("node:test");
const { appendFileSync } = require("node:fs");
const server = require("node:net").createServer().listen(0);
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
after(async () => { await wait(200); appendFileSync("ran", "slow "); });
describe("closes", () => {
  after(() => server.close());
  it("one", () => {});
});
test("open", () => { %s });
after(() => { appendFileSync("ran", "late "); %s });
"""


@pytest.mark.parametrize(
    ("test", "hook", "red"),
    [("", "", False), ('throw Error("test")', "", True), ("", 'throw Error("hook")', True)],
    ids=["green", "test fails", "hook fails"],
)
def test_node_part_ends_with_an_open_connection(node: str, tmp_path: Path, test: str, hook: str, red: bool) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text(OPEN_CONNECTION % (test, hook))
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    runner = CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path, timeout=20)
    assert runner(["node#api.cjs/open@1"]) == ({"node#api.cjs/open@1"} if red else set())
    assert (tmp_path / "ran").read_text() == "slow late "
    pick = next(tmp_path.glob("attempts/**/tests.txt"))
    assert subprocess.run([*command, "--file", pick, "--", "api.cjs"], cwd=tmp_path, timeout=20).returncode == red


def test_node_part_keeps_all_output_when_it_leaves_an_open_connection(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    text = 'after(() => { process.stdout.write("x".repeat(3e6) + "END"); process.stderr.write("y".repeat(3e6)); });'
    (tmp_path / "api.cjs").write_text(OPEN_CONNECTION % ("", "") + text)
    # The reader is late, so the pipe is full when Node wants to leave.
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs 2>&1 | (sleep 3; cat) > output"
    runner = CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path, timeout=20)
    assert runner(["node#api.cjs/open@1"]) == set()
    output = (tmp_path / "output").read_bytes()
    assert output.count(b"x") >= 3_000_000 and b"END" in output and output.count(b"y") >= 3_000_000


@pytest.mark.parametrize(
    "mode",
    ["--file pick", "--file pick --report report.xml", "--marks marks", "--in-process run"],
    ids=["part", "report", "marks", "in process"],
)
def test_node_ends_a_file_that_breaks_while_it_loads(node: str, tmp_path: Path, mode: str) -> None:
    """Requirement: Node does not wait for a server or a timer here, and the whole error arrives."""
    broken = 'setInterval(() => {}, 1000); throw Error("broken file ".repeat(30000) + "END");'
    (tmp_path / "api.cjs").write_text(OPEN_CONNECTION % ("", "") + broken)
    (tmp_path / "pick").write_text("node#api.cjs/open@1")
    run = f"{shlex.join(_node_test(node))} {mode} -- api.cjs"

    # The reader is late, so the pipe is full when Node wants to leave.
    subprocess.run(f"({run}; echo $? > code) 2>&1 | (sleep 1; cat) > output", shell=True, cwd=tmp_path, timeout=20)
    assert (tmp_path / "code").read_text() == "1\n"
    output = (tmp_path / "output").read_text()
    assert "broken file END" in output and "Node test worker failed" in output
    assert not (tmp_path / "report.xml").exists()
    assert {path.read_text() for path in tmp_path.rglob("*.status")} <= {"started\n"}


MODES = {
    "marks": "--marks run/marks.jsonl",
    "in process": "--in-process run",
    "part": "--file pick --report report.xml",
}
BREAK = 'test("one", () => {}); throw Error("broken");'
BROKEN_FILES = {
    "await never settles": 'test("one", () => {}); await new Promise(() => {}); test("two", () => { throw 1; });',
    "await before all tests": 'await new Promise(() => {}); test("one", () => {});',
    "exits with 0": 'test("one", () => {}); process.exit(0);',
    "own exit code": 'process.on("exit", () => { process.exitCode = 0; });' + BREAK,
    "exits again": 'process.on("exit", code => process.exit(code)); test("one", () => {}); process.exit(0);',
    "silent": "process.stderr.write = () => true;" + BREAK,
    "silent with a timer": "setInterval(() => {}, 1000); process.stderr.write = () => true;" + BREAK,
    "exit replaced": "setInterval(() => {}, 1000); process.exit = () => {};" + BREAK,
}


@pytest.mark.parametrize(
    ("case", "mode"),
    [
        (case, mode)
        for case in BROKEN_FILES
        for mode in MODES
        if mode == "marks" or case in {"await never settles", "silent"}
    ],
)
def test_node_refuses_a_file_that_never_finishes_loading(node: str, tmp_path: Path, case: str, mode: str) -> None:
    """Requirement: no green end without all tests of a file, and the marks of the file before it stay."""
    code = BROKEN_FILES[case]
    (tmp_path / "run").mkdir()
    (tmp_path / "good.cjs").write_text('require("node:test")("fine", () => {});')
    (tmp_path / "api.mjs").write_text(f'import test from "node:test"; {code}')
    (tmp_path / "pick").write_text("node#good.cjs/fine@1\nnode#api.mjs/one@1")
    run = [*_node_test(node), *MODES[mode].split(), "--", "good.cjs", "api.mjs"]
    result = subprocess.run(run, cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert result.returncode == 1
    assert ("never finished loading" in result.stderr) == ("await" in code)
    assert ("Error: broken" in result.stderr) == (BREAK in code)
    assert not (tmp_path / "report.xml").exists()
    if mode != "part":
        rows = [json.loads(line) for line in (tmp_path / "run/marks.jsonl").read_text().splitlines()]
        assert rows[0]["test"] == "node#good.cjs/fine@1" and "api.mjs stopped" in rows[-1]["error"]
        assert {path.read_text() for path in tmp_path.rglob("*.status")} == {"started\n"}


@pytest.mark.parametrize("mode", MODES)
def test_node_waits_for_a_file_that_loads_slowly(node: str, tmp_path: Path, mode: str) -> None:
    (tmp_path / "run").mkdir()
    (tmp_path / "api.mjs").write_text("""
import test from "node:test";
test("early", () => {});
await new Promise(done => setTimeout(done, 300));
await test("awaited", () => {});
test.describe("group", async () => {
  await new Promise(done => setTimeout(done, 50));
  test("inner", () => {});
});
test("late", () => {});
""")
    tests = [f"node#api.mjs/{name}@1" for name in ("early", "awaited", "group@1/inner", "late")]
    (tmp_path / "pick").write_text("\n".join(tests))
    run = [*_node_test(node), *MODES[mode].split(), "--", "api.mjs"]
    subprocess.run(run, cwd=tmp_path, check=True, timeout=20)
    if mode != "part":
        assert [mark.test for mark in SuiteJoin.read(tmp_path / "run/marks.jsonl").marks] == tests


LATE_WORK = """
const test = require("node:test");
const http = require("node:http");
const later = work => setTimeout(work, 1500);
const fail = () => { throw Error("late"); };
const slow = (extra = "") => new Promise(resolve => {
  const server = http.createServer((request, answer) => {
    if (extra) answer.write(extra);
    later(() => answer.end("late"));
  });
  server.listen(0, () => resolve("http://127.0.0.1:" + server.address().port));
});
const open = require("node:net").createServer().listen(0);
test("part", async () => { %s });
"""


@pytest.mark.parametrize(
    "work",
    [
        "later(fail);",
        'later(() => Promise.reject(Error("late")));',
        """require("node:child_process").spawn(process.execPath, ["-e", "setTimeout(() => process.exit(1), 1500)"])
             .on("exit", code => code && fail());""",
        """require("node:child_process").exec(`"${process.execPath}" -e "setTimeout(() => {}, 1500)"`, fail);""",
        'new (require("node:worker_threads").Worker)("setTimeout(() => { throw 1 }, 1500)", { eval: true });',
        'require("node:crypto").pbkdf2("a", "b", 25e5, 64, "sha512", fail);',
        "http.get(await slow(), fail);",
        'http.get(await slow("first"), answer => answer.resume().on("end", fail));',
        "fetch(await slow()).then(fail);",
        'fetch(await slow("first")).then(answer => answer.text()).then(fail);',
    ],
    ids=["timer", "rejection", "child", "exec", "worker", "thread pool", "http", "http body", "fetch", "fetch body"],
)
def test_node_part_waits_for_work_that_can_still_fail(node: str, tmp_path: Path, work: str) -> None:
    """Requirement: A check that fails after the last hook makes a part red, also next to an open connection."""
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text(LATE_WORK % work)
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    runner = CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path, timeout=30)
    assert runner(["node#api.cjs/part@1"]) is None


def test_node_part_lets_late_work_finish(node: str, tmp_path: Path) -> None:
    """Requirement: A check on exit sees the work that a test left behind, as in a plain run."""
    command = _node_test(node)
    work = 'let done; later(() => { done = true; }); process.on("exit", () => { if (!done) process.exitCode = 3; });'
    (tmp_path / "api.cjs").write_text(LATE_WORK % work)
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    assert (
        CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path, timeout=20)(["node#api.cjs/part@1"])
        == set()
    )


def test_node_part_waits_when_node_cannot_list_the_connections(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    work = "process._getActiveHandles = undefined; setTimeout(() => open.close(), 2500);"
    (tmp_path / "api.cjs").write_text(LATE_WORK % work)
    (tmp_path / "pick").write_text("node#api.cjs/part@1")
    done = subprocess.run([*command, "--file", "pick", "--", "api.cjs"], cwd=tmp_path, timeout=20, capture_output=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    "work",
    [
        "",
        """http.get({ port: http.createServer((request, answer) => answer.end("x")).listen(0).address().port,
             agent: new http.Agent({ keepAlive: true }) }, answer => answer.resume());""",
    ],
    ids=["server", "answered request"],
)
def test_node_part_names_a_server_that_it_does_not_wait_for(node: str, tmp_path: Path, work: str) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text(LATE_WORK % work)
    (tmp_path / "pick").write_text("node#api.cjs/part@1")
    done = subprocess.run([*command, "--file", "pick", "--", "api.cjs"], cwd=tmp_path, timeout=20, capture_output=True)
    assert done.returncode == 0, done.stderr
    assert b"The picked tests of api.cjs leave a server open. Node does not wait for it." in done.stderr


@pytest.mark.parametrize(
    "work",
    [
        """const query = require("node:net").connect(await slow().then(url => new URL(url).port));
        query.write("GET / HTTP/1.1\\r\\nHost: a\\r\\n\\r\\n");
        query.on("data", fail);""",
        'require("node:net").connect(open.address().port);',
        """const url = "ws://127.0.0.1:" + http.createServer().on("upgrade", (request, socket) => {
             const key = request.headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
             const accept = require("node:crypto").createHash("sha1").update(key).digest("base64");
             socket.write("HTTP/1.1 101 x\\r\\nUpgrade: websocket\\r\\nConnection: Upgrade\\r\\n" +
               `Sec-WebSocket-Accept: ${accept}\\r\\n\\r\\n`);
           }).listen(0).address().port;
           await new Promise(resolve => { new WebSocket(url).onopen = resolve; });""",
    ],
    ids=["open query", "idle", "websocket"],
)
def test_node_part_with_an_open_client_brings_back_the_test_that_closes_it(
    node: str, tmp_path: Path, work: str
) -> None:
    """Requirement: Nobody can tell if such a connection still gets an answer, so the part never counts as green."""
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text(
        LATE_WORK % work
        + """
let ran = false;
test("closes", () => { ran = true; });
test.after(async () => {
  await new Promise(resolve => setTimeout(resolve, 200));
  if (ran) for (const item of process._getActiveHandles()) if (item.remoteAddress) item.destroy();
});
"""
    )
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    runner = CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path, timeout=20)
    assert runner(["node#api.cjs/part@1"]) is None
    assert "leave a client connection open" in next(tmp_path.glob("attempts/**/output.txt")).read_text()
    assert runner(["node#api.cjs/part@1", "node#api.cjs/closes@1"]) == set()


def test_node_full_suite_still_waits_for_an_open_connection(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text("""
const test = require("node:test");
const { writeFileSync } = require("node:fs");
const server = require("node:net").createServer().listen(0);
test("passed", () => {});
setTimeout(() => server.close(() => writeFileSync("closed", "")), 2500);
""")
    subprocess.run([*command, "--marks", "marks", "--", "api.cjs"], cwd=tmp_path, check=True, timeout=20)
    assert (tmp_path / "closed").exists()


def test_node_failed_suite_setup_fails_only_its_own_tests(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text("""
const { test, describe, it, before, after } = require("node:test");
const server = require("node:http").createServer((req, res) => res.end());
before(() => new Promise(resolve => server.listen(0, "127.0.0.1", resolve)));
after(() => server.close());
const call = async route => (await fetch("http://127.0.0.1:" + server.address().port + route)).text();
test("first", () => call("/first"));
describe("broken", () => {
  before(async () => { await call("/setup"); throw Error("no database"); });
  it("one", () => call("/one"));
  describe("deep", () => { it("two", () => call("/two")); });
  it.skip("three", () => {});
});
test("last", () => call("/last"));
""")
    folder = tmp_path / "run"
    result = subprocess.run([*command, "--in-process", folder, "--", "api.cjs"], cwd=tmp_path, timeout=15)
    assert result.returncode == 1
    join = SuiteJoin.read(folder / "marks.jsonl")
    outcomes = {row.test.removeprefix("node#api.cjs/"): row.outcome for row in join.marks}
    assert outcomes == {
        "first@1": "passed",
        "broken@1/one@1": "failed",
        "broken@1/deep@1/two@1": "failed",
        "broken@1/three@1": "skipped",
        "last@1": "passed",
    }
    calls = [(call.test.removeprefix("node#api.cjs/"), call.target) for call in join.run_folder(folder).calls]
    assert calls == [("first@1", "/first"), ("broken@1/one@1", "/setup"), ("last@1", "/last")]
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    runner = CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path)
    broken = "node#api.cjs/broken@1/deep@1/two@1"
    assert runner([broken, "node#api.cjs/last@1"]) == {broken}


def test_node_names_a_child_that_outlives_its_parent(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text("""
const test = require("node:test");
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
test("parent", { timeout: 50 }, async t => { await t.test("child", () => wait(150)); });
test("last", () => wait(300));
""")
    result = subprocess.run(
        [*command, "--marks", "marks", "--", "api.cjs"], cwd=tmp_path, capture_output=True, text=True, timeout=15
    )
    assert result.returncode == 1
    assert 'node:test ended "child" out of order' in result.stderr


def test_node_broken_file_invalidates_repair_even_with_a_failed_test(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text("""
const test = require("node:test");
test("red", () => { throw Error("failed"); });
throw Error("broken file");
""")
    run = shlex.join(command) + " --file {file} --report {report} -- api.cjs"
    assert CommandRunner(run, tmp_path / "attempts", JUnitIds(), cwd=tmp_path)(["node#api.cjs/red@1"]) is None


def test_node_runtime_skip_and_todo_keep_their_own_requests(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "api.cjs").write_text("""
const test = require("node:test");
const server = require("node:http").createServer((req, res) => res.end("ok"));
test.before(() => new Promise(resolve => server.listen(0, "127.0.0.1", resolve)));
const call = async route => (await fetch("http://127.0.0.1:" + server.address().port + route)).text();
test("skip", async t => { await call("/skip"); t.skip("not available"); });
test("real", () => call("/real"));
test.todo("later", () => call("/todo"));
test.after(() => server.close());
""")
    folder = tmp_path / "run"
    subprocess.run([*command, "--in-process", folder, "--", "api.cjs"], cwd=tmp_path, check=True, timeout=15)
    suite = SuiteJoin.read(folder / "marks.jsonl").run_folder(folder)
    assert [(call.test, call.target) for call in suite.calls] == [
        ("node#api.cjs/skip@1", "/skip"),
        ("node#api.cjs/real@1", "/real"),
        ("node#api.cjs/later@1", "/todo"),
    ]
    assert [call.target for call in suite.calls if suite.passed(call.test)] == ["/real"]


def test_a_killed_runner_leaves_unfinished_marks_and_exchanges(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text(r"""
const fs = require("node:fs");
const row = {test:"a", start_ns:1, end_ns:3, outcome:process.env.CRASH === "exit" ? "passed" : "failed"};
fs.appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify(row) + "\n");
fs.appendFileSync(process.env.LESSTESTS_EXCHANGES, '{"ns":2,"error":"closed"}\n');
if (process.env.CRASH === "kill") process.kill(process.pid, "SIGKILL");
process.exitCode = 1;
""")
    for crash in ("", "kill", "exit"):
        folder = tmp_path / (crash or "red")
        args = [node, Watch.plugin_folder() / "run.cjs", "mocha", "--in-process", folder]
        result = subprocess.run(args, cwd=tmp_path, env=dict(os.environ, CRASH=crash), check=False, capture_output=True)
        assert result.returncode == 1
        marks, exchanges = folder / "marks.jsonl", folder / "exchanges.jsonl"
        if os.name == "posix":
            for path in folder.glob("*.status"):
                assert path.stat().st_mode & 0o077 == 0
        if crash:
            with pytest.raises(ValueError, match="interrupted"):
                SuiteJoin.read(marks)
            with pytest.raises(ValueError, match="interrupted"):
                SuiteJoin([]).recording(exchanges)
        else:
            join = SuiteJoin.read(marks)
            join.write(folder)
            assert join.unanswered == 1
            exchanges.write_text("")
            with pytest.raises(ValueError, match="exchanges.jsonl"):
                join.write(folder)


def test_direct_fetch_preserves_results_and_records_outer_requests_once(node: str, tmp_path: Path) -> None:
    script = r"""
const assert = require("node:assert/strict");
const Marks = require(process.argv[1]);
const wrap = require(process.argv[2]);
const data = Buffer.alloc(160001, 255);
const failure = new Error("expected");
const nested = wrap(() => new Response("inside"));
const app = {
  fetch: wrap(async function(req, extra) {
    assert.equal(this, app);
    assert.equal(extra, 42);
    assert.equal(await nested(new Request("http://x/inner")).text(), "inside");
    assert.deepEqual(Buffer.from(await req.arrayBuffer()), data);
    return new Response(data, {status:201});
  })
};
const response = new Response(null, {status:204});
const sync = wrap(() => response);
const input = new Request("http://x/b");
assert.equal(sync(input), response);
const m = new Marks();
m.select(1, "api.js", ["first"]);
m.start(1);
(async () => {
  const request = new Request("http://x/a%20b?q=%2F", {method:"POST", body:data});
  const result = await app.fetch(request, 42);
  assert.equal(result.status, 201);
  assert.deepEqual(Buffer.from(await result.arrayBuffer()), data);
  assert.equal(sync(input), response);
  assert.throws(() => wrap(() => { throw failure; })(input), e => e === failure);
  await assert.rejects(wrap(async () => { throw failure; })(input), e => e === failure);
  const rejected = wrap(async req => {
    assert.equal(await req.text(), "sent");
    await new Promise(resolve => setImmediate(resolve));
    throw failure;
  });
  await assert.rejects(rejected(new Request("http://x/reject", {method:"POST", body:"sent"})), e => e === failure);
  const unread = wrap(() => new Response(new ReadableStream({})));
  assert.equal(unread(input).status, 200);
  await new Promise(resolve => setImmediate(resolve));
  m.end(1, "passed");
  m.write();
  assert.equal(sync(input), response);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    env = dict(
        os.environ,
        LESSTESTS_MARKS=str(tmp_path / "marks.jsonl"),
        LESSTESTS_EXCHANGES=str(tmp_path / "exchanges.jsonl"),
        LESSTESTS_RUNNER="mocha",
        LESSTESTS_FILE="",
    )
    folder = Watch.plugin_folder()
    subprocess.run(
        [node, "-e", script, folder / "marks.cjs", folder / "fetch-app.cjs"], env=env, check=True, timeout=15
    )
    join = SuiteJoin.read(tmp_path / "marks.jsonl")
    calls = join.run_folder(tmp_path).calls
    first, second = [call for call in calls if call.status is not None]
    lost = [call for call in calls if call.status is None]
    assert [call.target for call in lost] == ["/b", "/b", "/reject"]
    assert lost[-1].request_body == b"sent"
    assert (first.method, first.target, first.status) == ("POST", "/a%20b?q=%2F", 201)
    assert first.request_body == first.answer_body == b"\xff" * 160001
    assert (second.test, second.target, second.status) == ("mocha#api.js/first@1", "/b", 204)
    assert join.unanswered == 4


def test_failed_retry_cannot_hide_a_runner_error(node: str, tmp_path: Path) -> None:
    jest = tmp_path / "node_modules/jest/bin/jest.js"
    jest.parent.mkdir(parents=True)
    jest.write_text(r"""
const fs = require("node:fs");
const row = { test: "jest#file/test@1", start_ns: 1, end_ns: 1 };
const report = process.argv.find(arg => arg.startsWith("--outputFile="));
if (report) fs.writeFileSync(report.slice(13), JSON.stringify({testResults: [{name: "file"}]}));
for (const outcome of ["failed", process.argv.includes("retry") ? "passed" : "failed"]) {
  fs.appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify({ ...row, outcome }) + "\n");
}
process.exitCode = 1;
""")
    marks = tmp_path / "marks.jsonl"
    command = [node, str(Watch.plugin_folder() / "run.cjs"), "jest", "--marks", str(marks)]
    failed = subprocess.run(command, cwd=tmp_path, capture_output=True, timeout=60)
    assert failed.returncode == 1 and SuiteJoin.read(marks).marks[-1].outcome == "failed"
    retry = subprocess.run([*command, "--", "retry"], cwd=tmp_path, capture_output=True, timeout=60)
    assert retry.returncode == 1 and b"outside a test" in retry.stderr
    with pytest.raises((OSError, ValueError)):
        SuiteJoin.read(marks)


def test_vitest_applies_the_hook_in_each_resolved_project(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/vitest"
    package.mkdir(parents=True)
    (package / "node.js").write_text("""
exports.parseCLI = () => ({ filter: ["test"], options: {} });
exports.startVitest = async () => ({ close() {} });
exports.createVitest = async () => ({
  projects: [{ config: {} }, { config: { maxConcurrency: 5 } }],
  state: { getFiles: () => [{filepath: "test"}] },
  async start(filter) {
    for (const {config} of this.projects) {
      if (filter[0] !== "test" || !config.runner.endsWith("vitest.mjs") || config.maxConcurrency !== 1) throw Error();
      require("node:fs").appendFileSync(process.env.LESSTESTS_MARKS, '{"test":"vitest#test/a@1","start_ns":1}\\n');
    }
  },
  async close() {}
});
""")
    marks = tmp_path / "marks"
    command = [node, Watch.plugin_folder() / "run.cjs", "vitest", "--marks", marks]
    subprocess.run(command, cwd=tmp_path, check=True)
    assert len(marks.read_text().splitlines()) == 2


def test_a_successful_runner_cannot_seal_empty_logs(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text("process.exit(0)")
    command = [node, Watch.plugin_folder() / "run.cjs", "mocha", "--in-process", "run"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, check=False)
    assert result.returncode and b"No test marks" in result.stderr
    for name in ("marks", "exchanges"):
        assert (tmp_path / f"run/{name}.jsonl.status").read_text() == "started\n"


def test_jest_rejects_one_unmarked_file_among_two(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/jest/bin"
    package.mkdir(parents=True)
    (package / "jest.js").write_text("""
const fs = require("node:fs");
fs.writeFileSync(process.env.LESSTESTS_MARKS, '{"test":"jest#one.js/a@1","start_ns":1}\\n');
const report = process.argv.find(arg => arg.startsWith("--outputFile="));
if (report) fs.writeFileSync(report.slice(13), JSON.stringify({testResults:[{name:"one.js"},{name:"two.js"}]}));
""")
    command = [node, Watch.plugin_folder() / "run.cjs", "jest", "--marks", "marks"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, check=False)
    assert result.returncode and b"two.js" in result.stderr
    assert (tmp_path / "marks.status").read_text() == "started\n"


@pytest.mark.parametrize("both", [False, True])
def test_jest_refuses_one_test_file_in_two_projects(node: str, tmp_path: Path, both: bool) -> None:
    modules = tmp_path / "node_modules"
    (modules / "jest-environment-node").mkdir(parents=True)
    (modules / "jest-environment-node/index.js").write_text("exports.TestEnvironment = class {};")
    (modules / "jest/bin").mkdir(parents=True)
    (modules / "jest/bin/jest.js").write_text("""
const Environment = require(process.argv.find(arg => arg.startsWith("--env=")).slice(6));
for (const id of process.argv.includes("both") ? ["a", "b"] : ["a"]) {
  const config = { globalConfig: { projects: ["a", "b"] }, projectConfig: { id } };
  const env = new Environment(config, { testPath: "api.test.js" });
  const test = { name: "read", errors: [] };
  const rootDescribeBlock = { children: [test] };
  for (const name of ["run_start", "run_describe_start", "test_started", "test_done",
                      "run_describe_finish", "run_finish"]) {
    env.handleTestEvent({ name, test, describeBlock: rootDescribeBlock }, { rootDescribeBlock });
  }
}
const report = process.argv.find(arg => arg.startsWith("--outputFile="));
const results = JSON.stringify({ testResults: [{ name: "api.test.js" }] });
if (report) require("node:fs").writeFileSync(report.slice(13), results);
""")
    (tmp_path / "pick").write_text("jest#api.test.js/read@1\n")
    for mode in (["--marks", "marks"], ["--file", "pick"]):
        command = [node, Watch.plugin_folder() / "run.cjs", "jest", *mode, "--", *["both"] * both]
        result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
        assert result.returncode == both, result.stderr
        assert ("Jest ran api.test.js in more than one project" in result.stderr) == both
    if not both:
        assert len(SuiteJoin.read(tmp_path / "marks").marks) == 1


def test_vitest_reused_worker_writes_each_file_once(node: str, tmp_path: Path) -> None:
    for source in ("marks.cjs", "vitest.mjs"):
        shutil.copy(Watch.plugin_folder() / source, tmp_path)
    package = tmp_path / "node_modules/vitest"
    package.mkdir(parents=True)
    (package / "index.js").write_text("exports.TestRunner = class { onAfterRunFiles() {} };")
    script = """
import Runner from "./vitest.mjs";
const runner = new Runner();
for (const filepath of ["one.js", "two.js"]) {
  runner.onCollected([{ tasks: [{ name: "test", file: { filepath } }] }]);
  runner.onAfterRunFiles();
}
"""
    marks = tmp_path / "marks"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="vitest")
    subprocess.run([node, "--input-type=module", "-e", script], cwd=tmp_path, env=env, check=True)
    assert len(marks.read_text().splitlines()) == 2


def test_jest_starts_a_concurrent_test_inside_its_own_window(node: str, tmp_path: Path) -> None:
    """Jest 29 starts every concurrent body before the first test and only waits for it later."""
    modules = tmp_path / "node_modules/jest-environment-node"
    modules.mkdir(parents=True)
    (modules / "index.js").write_text("exports.TestEnvironment = class {};")
    script = """
const env = new (require(process.argv[1]))({}, { testPath: "api.test.js" });
const now = () => (performance.timeOrigin + performance.now()) * 1e6;
let started;
const plain = { name: "plain", errors: [], fn: async () => {} };
const slow = { name: "slow", errors: [], concurrent: true, fn: async () => { started = now(); } };
const rootDescribeBlock = { children: [plain, slow] };
const emit = (name, test) =>
  env.handleTestEvent({ name, test, describeBlock: rootDescribeBlock }, { rootDescribeBlock });
(async () => {
  emit("run_start");
  emit("run_describe_start");
  const early = slow.fn();
  slow.fn = () => early;
  for (const test of [plain, slow]) {
    emit("test_start", test);
    emit("test_started", test);
    await test.fn();
    emit("test_done", test);
  }
  emit("run_describe_finish");
  emit("run_finish");
  console.log(started);
})();
"""
    marks = tmp_path / "marks"
    env = dict(os.environ, LESSTESTS_MARKS=str(marks), LESSTESTS_RUNNER="jest", LESSTESTS_FILE="")
    command = [node, "-e", script, Watch.plugin_folder() / "jest.cjs"]
    started = float(subprocess.check_output(command, cwd=tmp_path, env=env, text=True))
    slow = SuiteJoin.read(marks).marks[1]
    assert slow.start_ns <= started < slow.end_ns


def test_jest_rejects_a_second_json_destination_before_launch(node: str, tmp_path: Path) -> None:
    command = [node, Watch.plugin_folder() / "run.cjs", "jest", "--marks", "marks", "--", "--json", "--outputFile=x"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, check=False)
    assert result.returncode and b"Remove --outputFile" in result.stderr
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("setting", ["typecheck", "browser"])
def test_vitest_explains_unsupported_projects(setting: str, node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/vitest"
    package.mkdir(parents=True)
    (package / "node.js").write_text("""
exports.parseCLI = () => ({ filter: [], options: {} });
exports.createVitest = async () => ({
  projects: [{ config: { [process.env.SETTING]: {enabled: true} } }],
  async start() { throw Error("Should not run"); },
  async close() {}
});
""")
    command = [node, Watch.plugin_folder() / "run.cjs", "vitest", "--marks", "marks"]
    env = dict(os.environ, SETTING=setting)
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, check=False, env=env)
    assert result.returncode and b"Select only Node test projects" in result.stderr


def test_auto_keeps_node_startup_error_without_a_second_log_error(
    node: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text("""
console.error("The test server could not start.");
require("node:fs").appendFileSync(process.env.LESSTESTS_MARKS,
    '{"test":"mocha#a/b","start_ns":1,"end_ns":2,"outcome":"skipped"}\\n');
process.exitCode = 1;
""")
    with pytest.raises(SystemExit) as stopped:
        cli.main(["auto", "--in-process", "--out", "run", "--repair", "--", "mocha", "api.js"])
    error = capfd.readouterr().err
    assert "test server could not start" in error
    assert "marks.jsonl" not in error
    assert stopped.value.code == 1
    assert not Path("run/pick").exists()
    with pytest.raises(ValueError):
        SuiteJoin.read(Path("run/marks.jsonl"))


@pytest.mark.parametrize(
    ("runner", "args"),
    [("unknown", []), ("node", []), ("node", ["missing.js"]), ("jest", ["--outputFile=x"])],
)
def test_invalid_arguments_preserve_existing_marks(node: str, tmp_path: Path, runner: str, args: list[str]) -> None:
    marks = tmp_path / "marks"
    marks.write_text("original")
    command = [node, Watch.plugin_folder() / "run.cjs", runner, "--marks", "marks", "--", *args]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, check=False)
    assert result.returncode
    assert marks.read_text() == "original"
    assert not (tmp_path / "marks.status").exists()


@pytest.mark.parametrize("runner", ["mocha", "vitest"])
def test_bail_after_a_failure_does_not_seal_partial_marks(runner: str, node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules" / runner
    if runner == "mocha":
        (package / "bin").mkdir(parents=True)
        (package / "bin/mocha.js").write_text("""
const runner = new (require("node:events").EventEmitter)();
const suite = runner.suite = { tests: [], suites: [], bail: () => true };
const test = { file: "api.js", parent: suite, titlePath: () => ["one"],
               retriedTest: () => null, fullTitle: () => "one" };
suite.tests.push(test, { ...test, titlePath: () => ["two"] });
runner.grepTotal = () => suite.tests.length;
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
runner.emit("test", test);
runner.emit("fail", test, Error("stop"));
runner.emit("test end", test);
runner.emit("suite end", suite);
runner.emit("end");
process.exitCode = 1;
""")
    else:
        package.mkdir(parents=True)
        (package / "node.js").write_text(r"""
exports.parseCLI = () => ({ filter: [], options: { bail: 1 } });
exports.createVitest = async () => ({
  projects: [{ config: {} }],
  state: { getFiles: () => [{filepath: "test"}] },
  async start() {
    const row = {test: "vitest#test/a@1", start_ns: 1, outcome: "failed"};
    require("node:fs").appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify(row) + "\n");
    this.isCancelling = true;
    process.exitCode = 1;
  },
  async close() {}
});
""")
    marks = tmp_path / "marks"
    command = [node, Watch.plugin_folder() / "run.cjs", runner, "--marks", marks, "--", "--bail"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 1
    assert (tmp_path / "marks.status").read_text() == "started\n"
    assert "stopped early" in result.stderr


@pytest.mark.parametrize("replay", [False, True])
def test_failed_js_test_keeps_output_when_the_runner_masks_failure(node: str, tmp_path: Path, replay: bool) -> None:
    package = tmp_path / "node_modules/mocha/bin"
    package.mkdir(parents=True)
    (package / "mocha.js").write_text(r"""
const row = {test:"mocha#api.js/red@1", start_ns:1, end_ns:3, outcome:"failed"};
require("node:fs").appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify(row) + "\n");
""")
    test = "mocha#api.js/red@1"
    (tmp_path / "pick").write_text(test + "\n")
    flags = ["--file", "pick", "--report", "report.xml"] if replay else ["--marks", "marks.jsonl"]
    result = subprocess.run([node, Watch.plugin_folder() / "run.cjs", "mocha", *flags], cwd=tmp_path)
    assert result.returncode == 1
    if replay:
        runner = CommandRunner("", tmp_path, JUnitIds())
        assert runner.result(tmp_path / "report.xml", [test], result.returncode) == {test}
    else:
        assert SuiteJoin.read(tmp_path / "marks.jsonl").marks[0].outcome == "failed"


def test_jest_bail_without_a_report_explains_how_to_retry(node: str, tmp_path: Path) -> None:
    package = tmp_path / "node_modules/jest/bin"
    package.mkdir(parents=True)
    (package / "jest.js").write_text("process.exitCode = 1;")
    command = [node, Watch.plugin_folder() / "run.cjs", "jest", "--marks", "marks", "--", "--bail"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 1
    assert "Run Jest again without bail" in result.stderr
    assert "ENOENT" not in result.stderr


@pytest.mark.parametrize("mode", ["--marks", "--file"])
@pytest.mark.parametrize("runner", ["jest", "vitest"])
def test_a_coverage_minimum_of_the_full_suite_cannot_fail_a_run(
    runner: str, mode: str, node: str, tmp_path: Path
) -> None:
    package = tmp_path / "node_modules" / runner
    (package / "bin").mkdir(parents=True)
    pass_one = """
const fs = require("node:fs");
const row = {test: process.env.LESSTESTS_RUNNER + "#api.js/a@1", start_ns: 1, end_ns: 2, outcome: "passed"};
fs.appendFileSync(process.env.LESSTESTS_MARKS, JSON.stringify(row) + "\\n");
"""

    # The project asks for 80% and one test reaches 20%, as Jest and Vitest read those settings.
    (package / "bin/jest.js").write_text(f"""{pass_one}
const value = name => process.argv.filter(arg => arg.startsWith(name + "=")).map(arg => arg.slice(name.length + 1));
const output = value("--outputFile")[0];
if (output) fs.writeFileSync(output, JSON.stringify({{testResults: [{{name: "api.js"}}]}}));
const given = value("--coverageThreshold");
const minimum = given.length ? JSON.parse(given) : {{global: {{lines: 80}}}};
if (minimum.global?.lines > 20) process.exitCode = 1;
""")
    (package / "node.js").write_text(f"""
exports.parseCLI = () => ({{ filter: [], options: {{}} }});
exports.createVitest = async () => ({{
  config: {{ coverage: {{ enabled: true, thresholds: {{ lines: 80 }} }} }},
  projects: [{{ config: {{}} }}],
  state: {{ getFiles: () => [{{filepath: "api.js"}}] }},
  async start() {{
    {pass_one}
    if (this.config.coverage.thresholds?.lines > 20) process.exitCode = 1;
  }},
  async close() {{}}
}});
""")
    (tmp_path / "pick").write_text(f"{runner}#api.js/a@1\n")
    command = [node, Watch.plugin_folder() / "run.cjs", runner, mode, "pick" if mode == "--file" else "marks"]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_node_worker_gets_the_loader_of_the_launcher(node: str, tmp_path: Path) -> None:
    command = _node_test(node)
    (tmp_path / "loader.cjs").write_text("""
const { registerHooks } = require("node:module");
registerHooks({ resolve: (name, context, next) => next(name === "./lib.js" ? "./lib.cjs" : name, context) });
""")
    (tmp_path / "lib.cjs").write_text("module.exports = 1;")
    (tmp_path / "api.mjs").write_text('import { test } from "node:test"; import "./lib.js"; test("one", () => {});')
    args = [command[0], "--require", "./loader.cjs", *command[1:], "--in-process", "run", "--", "api.mjs"]
    subprocess.run(args, cwd=tmp_path, check=True, timeout=30)
    assert [mark.test for mark in SuiteJoin.read(tmp_path / "run/marks.jsonl").marks] == ["node#api.mjs/one@1"]
