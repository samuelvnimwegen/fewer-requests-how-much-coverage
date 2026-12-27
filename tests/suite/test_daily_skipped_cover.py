"""Check that a kept test that skips itself ends a daily run red, through the real Jest and Vitest adapters."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles
from lesstests.suite.watch import Watch

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")

# Jest and Vitest themselves are stand-ins that send the same events in the same order.
JEST = r"""
const args = process.argv.slice(2), files = [require("node:path").resolve("api.test.js")];
if (args.includes("--listTests")) return console.log(JSON.stringify(files));
const value = name => args.find(arg => arg.startsWith(name)).slice(name.length);
const env = new (require(value("--env=")))({}, { testPath: files[0] });
const tests = ["kept", "copy"].map(name => ({ name, errors: [] }));
if (process.env.SKIP) tests[0].mode = "skip";
const describeBlock = { children: tests };
const emit = (name, test) => env.handleTestEvent({ name, test, describeBlock }, { rootDescribeBlock: describeBlock });
emit("run_start");
emit("run_describe_start");
for (const test of tests) {
  emit("test_start", test);
  if (test.mode === "skip") emit("test_skip", test);
  else for (const name of ["test_started", "test_done"]) emit(name, test);
}
emit("run_describe_finish");
emit("run_finish");
const testResults = files.map(name => ({ name }));
require("node:fs").writeFileSync(value("--outputFile="), JSON.stringify({ testResults }));
"""
VITEST = r"""
const file = { filepath: require("node:path").resolve("api.test.js"), result: {} };
exports.parseCLI = () => ({ filter: [], options: {} });
exports.createVitest = async () => ({
  projects: [{ config: {} }],
  state: { getFiles: () => [file] },
  async getRelevantTestSpecifications() { return [{ moduleId: file.filepath }]; },
  async start() {
    const runner = new (await import(this.projects[0].config.runner)).default();
    file.tasks = ["kept", "copy"].map(name => ({ name, file, mode: "run", type: "test" }));
    if (process.env.SKIP === "declared") file.tasks[0].mode = "skip";
    runner.onCollected([file]);
    await runner.onBeforeRunSuite(file);
    for (const test of file.tasks) {
      await runner.onBeforeRunTask(test);
      if (test.mode === "skip") continue;

      // Vitest returns before onAfterRunTask when the test calls context.skip().
      const stops = process.env.SKIP === "running" && test.name === "kept";
      test.result = { state: stops ? "skip" : "pass" };
      if (!stops) runner.onAfterRunTask(test);
    }
    await runner.onAfterRunSuite(file);
    runner.onAfterRunFiles();
  },
  async close() {}
});
"""
RUNNER = """
exports.TestRunner = class {
  onBeforeRunSuite() {}
  onBeforeRunTask() {}
  onAfterRunTask() {}
  onAfterRunSuite() {}
  onAfterRunFiles() {}
};
"""
FILES = {
    "node_modules/jest/bin/jest.js": JEST,
    "node_modules/jest-environment-node/index.js": "exports.TestEnvironment = class {};",
    "node_modules/vitest/node.js": VITEST,
    "node_modules/vitest/index.js": RUNNER,
    "api.test.js": "",
}


class SkippingSuite:
    """One test file where `kept` covers `copy`, and `kept` can skip itself with the same source."""

    def __init__(self, root: Path, runner: str) -> None:
        self.root, self.runner = root, runner
        for name, text in FILES.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)

        # The adapters look for Jest and Vitest from their own folder.
        shutil.copytree(Watch.plugin_folder(), root / "plugin")
        self.kept, copy = (f"{runner}#api.test.js/{name}@1" for name in ("kept", "copy"))
        source = hashlib.sha256(b"").hexdigest()
        plan: dict[str, object] = {
            "version": 1,
            "recorded": 1,
            "sources": {self.kept: source, copy: source},
            "dropped": {copy: [self.kept]},
            "opened": {OpenedFiles.rule: OpenedFiles.digest(root, OpenedFiles.rule)},
        }
        (root / "daily.json").write_text(DailyPlan.encode(plan))

    def run(self, skip: str) -> subprocess.CompletedProcess[str]:
        """Start the daily run.

        Returns:
            The finished launcher.
        """
        command = ["node", "plugin/run.cjs", self.runner, "--daily", "daily.json"]
        env = dict(os.environ, SKIP=skip)
        return subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize(("runner", "skip"), [("jest", "declared"), ("vitest", "declared"), ("vitest", "running")])
def test_a_kept_test_that_skips_itself_ends_the_daily_run_red(tmp_path: Path, runner: str, skip: str) -> None:
    """Requirement: a test only stays out if the kept test really ran and passed in the same run."""
    suite = SkippingSuite(tmp_path, runner)
    passed = suite.run("")
    assert passed.returncode == 0, passed.stderr
    assert "1 ran, 1 left out, 0 new or changed" in passed.stdout
    skipped = suite.run(skip)
    assert skipped.returncode == 1
    assert "0 ran, 1 left out, 0 new or changed" in skipped.stdout
    assert f"{suite.kept} skipped" in skipped.stderr
