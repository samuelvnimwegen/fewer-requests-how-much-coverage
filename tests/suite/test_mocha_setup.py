import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.watch import SuiteJoin, Watch


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_mocha_keeps_requests_after_a_callback_finishes_inside_a_handler(tmp_path: Path) -> None:
    """Mocha calls the next hook or test straight from `done`, also when a request handler calls it."""
    module = tmp_path / "node_modules/mocha/bin/mocha.js"
    module.parent.mkdir(parents=True)
    module.write_text(r"""
const http = require("node:http");
const runner = new (require("node:events").EventEmitter)();
let handled;
const get = (path, done) => http.get({ port: server.address().port, path }, answer => answer.resume().on("end", done));
const server = http.createServer((request, response) => {
  if (request.url === "/upstream") return response.end();
  const done = handled;
  handled = undefined;
  done?.();
  get("/upstream", () => response.end());
});

class Runnable {
  constructor(name, body) { Object.assign(this, { file: "api.js", name, body }); }
  titlePath() { return [this.name]; }
  retriedTest() {}
  run(done) { this.body(done); }
}
const inHandler = path => done => { handled = done; get(path, () => {}); };
const hook = new Runnable("hook", inHandler("/login"));
const tests = [new Runnable("a", inHandler("/a")), new Runnable("b", done => get("/b", done))];
const suite = runner.suite = { tests, suites: [] };
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);

function next(index) {
  const test = suite.tests[index];
  if (!test) {
    runner.emit("suite end", suite);
    runner.emit("end");
    return server.close();
  }
  runner.emit("test", test);
  test.run(() => {
    runner.emit("pass", test);
    next(index + 1);
  });
}
server.listen(0, "127.0.0.1", () => {
  runner.emit("start");
  runner.emit("suite", suite);
  runner.emit("hook", hook);
  hook.run(() => next(0));
});
""")
    command = ["node", Watch.plugin_folder() / "run.cjs", "mocha", "--in-process", "run"]
    subprocess.run(command, cwd=tmp_path, check=True, timeout=15)
    recording = SuiteJoin.read(tmp_path / "run/marks.jsonl").run_folder(tmp_path / "run")

    # The first two answers end after the callback, so their rows can come later.
    calls = sorted((call.test, call.target) for call in recording.calls)
    assert calls == [("mocha#api.js/a@1", "/a"), ("mocha#api.js/a@1", "/login"), ("mocha#api.js/b@1", "/b")]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
@pytest.mark.parametrize("program", ["mocha.js", "mocha"], ids=["10", "9"])
def test_mocha_records_a_wrapped_login_started_while_loading_a_test_module(tmp_path: Path, program: str) -> None:
    """A module can start setup before Mocha constructs the reporter. Mocha 9 has no extension on its program."""
    module = tmp_path / "node_modules/mocha/bin" / program
    module.parent.mkdir(parents=True)
    module.write_text(r"""
const runner = new (require("node:events").EventEmitter)();
const test = {file: "api.js", titlePath: () => ["case"], retriedTest: () => null};
const suite = runner.suite = { tests: [test], suites: [] };
require(process.argv[process.argv.indexOf("--require") + 1]);
const dispatch = require(process.env.LESSTESTS_FETCH)(() => new Response(null, {status: 204}));
const ready = dispatch(new Request("http://localhost/login"));
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
runner.emit("test", test);
Promise.resolve(ready).then(() => dispatch(new Request("http://localhost/pets"))).then(() => setImmediate(() => {
  runner.emit("pass", test);
  runner.emit("suite end", suite);
  runner.emit("end");
}));
""")
    command = ["node", Watch.plugin_folder() / "run.cjs", "mocha", "--in-process", "run"]
    subprocess.run(command, cwd=tmp_path, check=True, timeout=15)
    folder = tmp_path / "run"
    join = SuiteJoin.read(folder / "marks.jsonl")
    recording = join.run_folder(folder)
    assert [(call.test, call.target) for call in recording.calls] == [("mocha#api.js/case@1", "/pets")]
    assert recording.unowned == 1
    assert join.unanswered == 0


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_mocha_refuses_a_test_made_while_the_suite_runs(tmp_path: Path) -> None:
    """A test from a `before` hook has no id, so a pick could never leave it out."""
    module = tmp_path / "node_modules/mocha/bin/mocha.js"
    module.parent.mkdir(parents=True)
    module.write_text(r"""
const runner = new (require("node:events").EventEmitter)();
const make = name => ({ file: "api.js", titlePath: () => [name], fullTitle: () => name, retriedTest: () => null });
const suite = runner.suite = { tests: [make("fixed")], suites: [] };
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
suite.tests.push(make("late"));
for (const test of suite.tests) {
  runner.emit("test", test);
  runner.emit("pass", test);
  runner.emit("test end", test);
}
runner.emit("suite end", suite);
runner.emit("end");
""")
    (tmp_path / "pick").write_text("mocha#api.js/fixed@1\n")
    for mode in (["--marks", "marks"], ["--file", "pick"]):
        command = ["node", Watch.plugin_folder() / "run.cjs", "mocha", *mode]
        result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=15)
        assert result.returncode == 1
        assert 'Mocha made the test "late" while the suite ran' in result.stderr
    assert (tmp_path / "marks.status").read_text() == "started\n"


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_mocha_6_runs_and_keeps_a_retry_with_its_original_test(tmp_path: Path) -> None:
    """Mocha before 10 has no file extension on its command and Mocha 6 has no retriedTest."""
    module = tmp_path / "node_modules/mocha/bin/mocha"
    module.parent.mkdir(parents=True)
    module.write_text(r"""
const runner = new (require("node:events").EventEmitter)();
const make = (title, retry) => ({file: "api.js", titlePath: () => [title], fullTitle: () => title,
                                 currentRetry: () => retry});
const first = make("first", 0), flaky = make("flaky", 0), again = make("flaky", 1), stops = make("flaky", 2);
const suite = runner.suite = { tests: [first, flaky], suites: [] };
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
runner.emit("test", first);
runner.emit("pass", first);
runner.emit("test", flaky);
runner.emit("test", again);
runner.emit("test", stops);
runner.emit(process.argv.includes("skip") ? "pending" : "pass", stops);
runner.emit("suite end", suite);
runner.emit("end");
""")
    command = ["node", Watch.plugin_folder() / "run.cjs", "mocha", "--marks"]
    for marks, options, last in [("passed", [], "passed"), ("skipped", ["--", "skip"], "skipped")]:
        subprocess.run([*command, marks, *options], cwd=tmp_path, check=True, timeout=15)
        rows = [(mark.test, mark.outcome) for mark in SuiteJoin.read(tmp_path / marks).marks]
        flaky = "mocha#api.js/flaky@1"
        assert rows == [("mocha#api.js/first@1", "passed"), (flaky, "failed"), (flaky, "failed"), (flaky, last)]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node")
def test_mocha_records_and_picks_a_suite_added_before_it_starts(tmp_path: Path) -> None:
    """An async describe with an await adds its suites while an earlier file runs."""
    module = tmp_path / "node_modules/mocha/bin/mocha.js"
    module.parent.mkdir(parents=True)
    module.write_text(r"""
const runner = new (require("node:events").EventEmitter)();
const make = (file, name) => ({ file, titlePath: () => [name], fullTitle: () => name, retriedTest: () => null });
const early = { tests: [make("a.js", "early")], suites: [] };
const added = { tests: [make("b.js", "same"), make("b.js", "same")], suites: [] };
const root = runner.suite = { tests: [], suites: [early] };
const count = suite => suite.tests.length + suite.suites.reduce((sum, child) => sum + count(child), 0);
runner.grepTotal = count;
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", root);
for (const suite of [early, added]) {
  runner.emit("suite", suite);
  for (const test of suite.tests) {
    if (suite === early) root.suites.push(added);
    runner.emit("test", test);
    runner.emit("pass", test);
    runner.emit("test end", test);
  }
  runner.emit("suite end", suite);
}
runner.emit("suite end", root);
runner.emit("end");
""")
    command = ["node", Watch.plugin_folder() / "run.cjs", "mocha"]
    subprocess.run([*command, "--marks", "marks"], cwd=tmp_path, check=True, timeout=15)
    early, same, last = "mocha#a.js/early@1", "mocha#b.js/same@1", "mocha#b.js/same@2"
    assert [mark.test for mark in SuiteJoin.read(tmp_path / "marks").marks] == [early, same, last]
    (tmp_path / "pick").write_text(f"{early}\n{last}\n")
    subprocess.run([*command, "--file", "pick", "--report", "report.xml"], cwd=tmp_path, check=True, timeout=15)
    report = (tmp_path / "report.xml").read_text()
    assert last.removeprefix("mocha#") in report
    assert same.removeprefix("mocha#") not in report
