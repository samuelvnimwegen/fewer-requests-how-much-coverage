import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.watch import SuiteJoin, Watch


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
