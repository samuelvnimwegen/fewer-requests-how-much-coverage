import hashlib
import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles
from lesstests.suite.watch import Watch

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")

# Each stand-in runs `part`, which starts the work of a case, and then `closer`, which stops it. Like the real runners
# they add an exit listener when they are done, and only their own flag ends the process.
MOCHA = r"""
const work = require(require("node:path").resolve("work.js"));
const runner = new (require("node:events").EventEmitter)();
const make = name => ({ file: "api.js", titlePath: () => [name], fullTitle: () => name, retriedTest: () => null });
const suite = runner.suite = { tests: [make("part"), make("closer")], suites: [] };
new (require(process.argv[process.argv.indexOf("--reporter") + 1]))(runner);
(async () => {
  runner.emit("start");
  runner.emit("suite", suite);
  for (const test of suite.tests) {
    // Mocha starts a retried test again, without a word about the attempt that failed.
    for (let left = work.attempts ?? 1; left; left--) runner.emit("test", test);
    await work[test.fullTitle()]?.();
    runner.emit("pass", test);
  }
  runner.emit("suite end", suite);
  runner.emit("end");
  await work.teardown?.();
  process.on("exit", () => { process.exitCode = 0; });
  if (process.argv.filter(arg => arg === "--exit").length === 1) process.exit();
})();
"""
JEST = r"""
const args = process.argv.slice(2), fs = require("node:fs"), path = require("node:path");
const file = path.resolve("api.js"), work = require(path.resolve("work.js"));
if (args.includes("--listTests")) {
  console.log(JSON.stringify([file]));
  process.exit();
}
const Environment = require(args.find(arg => arg.startsWith("--env=")).slice(6));
const root = { type: "describeBlock", name: "ROOT_DESCRIBE_BLOCK" };
root.children = ["part", "closer"].map(name => ({ type: "test", name, parent: root, errors: [] }));
(async () => {
  const environment = new Environment({ globalConfig: { projects: [] } }, { testPath: file });
  const send = (name, data) => environment.handleTestEvent({ name, ...data }, { rootDescribeBlock: root });
  await environment.setup();
  send("run_start");
  send("run_describe_start", { describeBlock: root });
  for (const test of root.children) {
    if (test.mode === "skip") {
      send("test_skip", { test });
      continue;
    }
    for (let left = work.attempts ?? 1; left > 1; left--) {
      send("test_start", { test });
      send("test_done", { test: Object.assign(test, { errors: ["first"] }) });
    }
    test.errors = [];
    send("test_start", { test });
    await work[test.name]?.();
    send("test_done", { test });
  }
  send("run_describe_finish", { describeBlock: root });
  send("run_finish");
  await environment.teardown();
  await work.teardown?.();
  const output = args.find(arg => arg.startsWith("--outputFile="));
  if (output) fs.writeFileSync(output.slice(13), JSON.stringify({ testResults: [{ name: file }] }));
  process.on("exit", () => {});
  if (args.filter(arg => arg === "--forceExit").length === 1) process.exit();
})();
"""
ENVIRONMENT = "module.exports = class { async setup() {} async teardown() {} };"

SERVER = """
const http = require("node:http"), net = require("node:net");
const listen = server => new Promise(resolve => server.listen(0, "127.0.0.1", () => resolve(server.address().port)));
const fail = () => { throw Error("late"); };
let item, server;
"""
LATE = {
    "timer": "exports.part = () => { item = setTimeout(fail, 1500); }; exports.closer = () => clearTimeout(item);",
    "child": """exports.part = () => {
        const wait = "setTimeout(() => {}, 1500)";
        require("node:child_process").execFile(process.execPath, ["-e", wait], fail);
    };""",
    "worker": """exports.part = () => {
        new (require("node:worker_threads").Worker)("setTimeout(() => { throw Error('late') }, 1500)", { eval: true });
    };""",
    "file work": """exports.part = () => {
        const later = n => require("node:fs").stat(".", () => n ? setTimeout(later, 500, n - 1) : fail());
        later(3);
    };""",
    "waiting request": """exports.part = async () => {
        const port = await listen(http.createServer((request, answer) => setTimeout(() => answer.end("x"), 1500)));
        http.get({ port, host: "127.0.0.1" }, fail);
    };""",
    "open answer": """exports.part = async () => {
        const server = http.createServer((request, answer) => {
            answer.write("x");
            setTimeout(() => answer.end("y"), 1500);
        });
        fetch(`http://127.0.0.1:${await listen(server)}`).then(answer => answer.text()).then(() => setTimeout(fail));
    };""",
}
CLIENT = """exports.part = async () => {
    const port = await listen(server = net.createServer(socket => socket.resume().on("error", () => {})));
    item = net.connect(port, "127.0.0.1");
    await new Promise(resolve => item.once("connect", resolve));
};
exports.closer = () => { item.destroy(); };"""
QUIET = {
    "server": "exports.part = () => listen(net.createServer());",
    "idle connection": """exports.part = async () => {
        const port = await listen(http.createServer((request, answer) => answer.end("x")));
        await (await fetch(`http://127.0.0.1:${port}`)).text();
    };""",
    "pool that closes itself": CLIENT + "const start = exports.part;"
    "exports.part = async () => { await start(); setTimeout(() => item.end(), 2500); };",
    "slow teardown": CLIENT
    + """exports.teardown = async () => {
        item.write("bye");
        await new Promise(resolve => setTimeout(resolve, 2500));
        await new Promise(resolve => item.end(resolve));
        server.close();
    };""",
}

# Two seconds stand for the thirty after which a part of the suite gives up.
FAST = "const wait = setTimeout; globalThis.setTimeout = (run, time, ...args) => wait(run, time / 15, ...args);"


class PartRun:
    """A project with a stand-in runner, whose picked part starts the work of one case."""

    def __init__(self, folder: Path, runner: str, work: str) -> None:
        self.folder, self.runner = folder, runner
        self.part, self.closer = (f"{runner}#api.js/{name}@1" for name in ("part", "closer"))
        program = folder / "node_modules" / runner / f"bin/{runner}.js"
        program.parent.mkdir(parents=True)
        program.write_text({"jest": JEST, "mocha": MOCHA}[runner])
        environment = folder / "node_modules/jest-environment-node/index.js"
        environment.parent.mkdir()
        environment.write_text(ENVIRONMENT)
        (folder / "api.js").write_text("")
        (folder / "work.js").write_text(SERVER + work)

    def command(self, *options: str) -> list[str]:
        """Return the command of the helper."""
        return ["node", str(Watch.plugin_folder() / "run.cjs"), self.runner, *options]

    def run(self, mode: str, *flags: str, preload: str = "") -> subprocess.CompletedProcess[str]:
        """Run only the test that starts the work.

        Returns:
            The finished process.
        """
        source = hashlib.sha256(b"").hexdigest()
        sources, dropped = {self.part: source, self.closer: source}, {self.closer: [self.part]}
        opened = {OpenedFiles.rule: OpenedFiles.digest(self.folder, OpenedFiles.rule)}
        plan = {"version": 1, "recorded": 1, "sources": sources, "dropped": dropped, "opened": opened}
        (self.folder / "picked").write_text(f"{self.part}\n" if mode == "--file" else DailyPlan.encode(plan))
        (self.folder / "preload.cjs").write_text(preload)
        env = os.environ | {"NODE_OPTIONS": f'--require="{self.folder / "preload.cjs"}"'}
        report = ["--report", "report.xml"] if mode == "--file" else []
        command = self.command(mode, "picked", *report, "--", *flags)
        return subprocess.run(command, cwd=self.folder, env=env, capture_output=True, text=True, timeout=20)


both = pytest.mark.parametrize("runner", ["jest", "mocha"])
parts = pytest.mark.parametrize("mode", ["--file", "--daily"])


@parts
@pytest.mark.parametrize(("runner", "flag"), [("jest", "--forceExit"), ("mocha", "--exit")])
@pytest.mark.parametrize("work", [*LATE.values(), CLIENT], ids=[*LATE, "client"])
def test_the_flag_of_the_user_still_ends_a_part_at_once(
    tmp_path: Path, runner: str, flag: str, mode: str, work: str
) -> None:
    result = PartRun(tmp_path, runner, work).run(mode, flag)
    assert result.returncode == 0, result.stderr


@both
@parts
@pytest.mark.parametrize("work", QUIET.values(), ids=QUIET)
def test_a_part_of_the_suite_ends_with_an_open_connection(tmp_path: Path, runner: str, mode: str, work: str) -> None:
    result = PartRun(tmp_path, runner, work).run(mode)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "report.xml").exists() == (mode == "--file")
    assert "client connection open" not in result.stderr


@both
@parts
@pytest.mark.parametrize("work", LATE.values(), ids=LATE)
def test_a_late_failure_makes_a_part_of_the_suite_red(tmp_path: Path, runner: str, mode: str, work: str) -> None:
    result = PartRun(tmp_path, runner, work).run(mode)
    assert result.returncode
    assert "Work of the picked tests failed after the last one." in result.stderr
    assert not (tmp_path / "report.xml").exists()


@both
@parts
def test_an_open_client_does_not_count_as_green(tmp_path: Path, runner: str, mode: str) -> None:
    result = PartRun(tmp_path, runner, CLIENT).run(mode)
    assert result.returncode == 1
    assert "The picked tests leave a client connection open." in result.stderr
    assert not (tmp_path / "report.xml").exists()


@both
@parts
@pytest.mark.parametrize(
    ("work", "preload"),
    [
        ("exports.part = () => { setInterval(() => {}, 100); };", FAST),
        (QUIET["server"], f"{FAST} process._getActiveHandles = undefined;"),
    ],
    ids=["interval", "no list of connections"],
)
def test_work_without_an_end_does_not_count_as_green(
    tmp_path: Path, runner: str, mode: str, work: str, preload: str
) -> None:
    result = PartRun(tmp_path, runner, work).run(mode, preload=preload)
    assert result.returncode == 1
    assert "still runs 30 seconds after the last one" in result.stderr
    assert "TypeError" not in result.stderr


@both
@pytest.mark.parametrize(
    "work",
    [LATE["timer"], CLIENT, LATE["timer"] + "exports.attempts = 2;"],
    ids=["timer", "client", "timer after a retry"],
)
def test_repair_brings_back_the_test_that_stops_the_work(tmp_path: Path, runner: str, work: str) -> None:
    project = PartRun(tmp_path, runner, work)
    (tmp_path / "order").write_text(f"{project.part}\n{project.closer}\n")
    (tmp_path / "kept").write_text(f"{project.part}\n")
    # Otherwise a retry is red by itself.
    (tmp_path / "reduction.json").write_text(json.dumps({"retried": [project.part, project.closer]}))
    run = f"{shlex.join(project.command())} --file {{file}} --report {{report}}"
    paths = [f"--{name}={tmp_path / name}" for name in ("order", "kept", "out")]
    main(["repair", *paths, f"--cwd={tmp_path}", f"--run={run}", "--ids=junit", "--repeats=1"])
    lists = [path.read_text().split() for path in (tmp_path / "out").glob("*.txt")]
    assert [project.part, project.closer] in lists
