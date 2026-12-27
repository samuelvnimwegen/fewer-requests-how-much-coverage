import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.watch import Watch

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")

# Each stand-in leaves a connection open, like a file whose tests and closing hook do not run.
MOCHA = r"""
const runner = new (require("node:events").EventEmitter)();
const make = name => ({ file: "api.js", titlePath: () => [name], fullTitle: () => name, retriedTest: () => null });
const suite = runner.suite = { tests: [make("copy"), make("owner")], suites: [] };
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
runner.emit("start");
runner.emit("suite", suite);
for (const test of suite.tests) {
  runner.emit("test", test);
  runner.emit("pass", test);
}
runner.emit("suite end", suite);
runner.emit("end");
setInterval(() => {}, 1000);
if (process.argv.filter(arg => arg === "--exit").length === 1) process.exit();
"""
JEST = r"""
const args = process.argv.slice(2), fs = require("node:fs"), path = require("node:path");
if (args.includes("--listTests")) {
  console.log(JSON.stringify([path.resolve("api.js")]));
  process.exit();
}
const Marks = require(path.join(path.dirname(args.find(arg => arg.startsWith("--env=")).slice(6)), "marks.cjs"));
const marks = new Marks(), tests = [];
for (const name of ["copy", "owner"]) if (marks.select(name, path.resolve("api.js"), [name])) tests.push(name);
const omitted = new Set();
marks.applyDaily(test => omitted.add(test));
for (const test of tests.filter(test => !omitted.has(test))) {
  marks.start(test);
  marks.end(test, "passed");
}
marks.write();
const output = args.find(arg => arg.startsWith("--outputFile="));
if (output) fs.writeFileSync(output.slice(13), JSON.stringify({ testResults: [{ name: path.resolve("api.js") }] }));
setInterval(() => {}, 1000);
if (args.filter(arg => arg === "--forceExit").length === 1) process.exit();
"""


@pytest.mark.parametrize("mode", ["--file", "--daily"])
@pytest.mark.parametrize(("runner", "flag"), [("jest", "--forceExit"), ("mocha", "--exit")])
@pytest.mark.parametrize("own", [False, True], ids=["plain", "own flag"])
def test_a_part_of_the_suite_ends_with_an_open_connection(
    tmp_path: Path, runner: str, flag: str, mode: str, own: bool
) -> None:
    program = tmp_path / "node_modules" / runner / f"bin/{runner}.js"
    program.parent.mkdir(parents=True)
    program.write_text({"jest": JEST, "mocha": MOCHA}[runner])
    (tmp_path / "api.js").write_text("")
    copy, owner = (f"{runner}#api.js/{name}@1" for name in ("copy", "owner"))
    source = hashlib.sha256(b"").hexdigest()
    plan = {"version": 1, "recorded": 1, "sources": {copy: source, owner: source}, "dropped": {copy: [owner]}}
    (tmp_path / "part").write_text(f"{owner}\n" if mode == "--file" else DailyPlan.encode(plan))
    command = ["node", str(Watch.plugin_folder() / "run.cjs"), runner, mode, "part", "--", *([flag] if own else [])]
    result = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
