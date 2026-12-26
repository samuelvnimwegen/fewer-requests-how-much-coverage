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


@pytest.mark.parametrize("runner", ["jest", "vitest", "mocha", "playwright"])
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
const suite = runner.suite = { tests: [test, skip], suites: [] };
new (require(process.argv[1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
runner.emit("test", test);
runner.emit("pass", test);
runner.emit("test end", test);
runner.emit("pending", skip);
runner.emit("fail", { type: "hook", parent: suite, fullTitle: () => "after" }, Error("cleanup"));
runner.emit("suite end", suite);
runner.emit("end");
"""
    active, skipped = _reporter(node, tmp_path, "mocha", script).marks
    assert (active.outcome, skipped.outcome) == ("failed", "skipped")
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
    assert join.owner(124_999_999) == retry.test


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
    assert join.owner(110_000_000) == join.marks[0].test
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
  if (req.url === "/abort") return res.destroy();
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
  await assert.rejects(fetch(url + "/abort", {method:"POST"}));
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
    first, second, rejected = recording.calls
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
