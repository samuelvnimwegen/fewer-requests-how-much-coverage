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
def test_mocha_records_a_wrapped_login_started_while_loading_a_test_module(tmp_path: Path) -> None:
    """A module can start setup before Mocha constructs the reporter."""
    module = tmp_path / "node_modules/mocha/bin/mocha.js"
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
