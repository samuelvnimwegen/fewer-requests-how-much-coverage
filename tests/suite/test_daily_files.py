import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles
from lesstests.suite.rotation import Rotation
from lesstests.suite.watch import Watch

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")

# Each file is a worker of its own, as in Jest and Vitest. A line of a test file is one test with its outcome.
WORKERS = r"""
const fs = require("node:fs"), path = require("node:path");
const Marks = require(path.join(process.env.PLUGIN, "marks.cjs"));
const all = () => fs.readdirSync(".").filter(name => name.endsWith(".test.js")).sort();
const work = files => {
  for (const file of files) {
    if (process.env.EDIT === file) fs.appendFileSync(file, "\n");
    const marks = new Marks(), tests = [];
    if (file === process.env.NO_MARKS) continue;
    for (const line of fs.readFileSync(file, "utf8").split("\n").filter(Boolean)) {
      const [title, outcome] = line.split(" ");
      const test = { title: file === process.env.RENAME ? title + "2" : title, outcome: process.env[title] || outcome };
      if (marks.select(test, path.resolve(file), [test.title])) tests.push(test);
    }
    const omitted = new Set();
    marks.applyDaily(test => omitted.add(test));
    for (const test of tests.filter(test => !omitted.has(test))) {
      if (test.outcome === "retried") {
        marks.start(test);
        marks.end(test, "failed");
        test.outcome = "passed";
      }
      if (test.outcome !== "skipped") marks.start(test);
      marks.end(test, test.outcome);
      if (test.outcome === "failed") process.exitCode = 1;
    }
    marks.write();
  }
};
"""
JEST = r"""
const args = process.argv.slice(2), only = args.filter(arg => arg.endsWith(".test.js"));
const files = only.length ? only : all();
if (args.includes("--listTests")) {
  if (process.env.NO_LIST) throw Error("No list");
  console.log(JSON.stringify(files.map(file => path.resolve(file))));
} else {
  work(files);
  const output = args.find(arg => arg.startsWith("--outputFile=")).slice(13);
  fs.writeFileSync(output, JSON.stringify({ testResults: files.map(name => ({ name: path.resolve(name) })) }));
}
"""
VITEST = r"""
const pick = filter => filter.length ? filter : all();
exports.parseCLI = ([, , ...args]) => ({ filter: args.filter(arg => arg.endsWith(".test.js")), options: {} });
exports.createVitest = async () => ({
  projects: [{ config: {} }],
  config: { shard: process.env.SHARD && { index: 1, count: 2 } },
  async getRelevantTestSpecifications(filter) {
    if (process.env.NO_LIST) throw Error("No list");
    return pick(filter).map(file => ({ moduleId: path.resolve(file) }));
  },
  async start(filter) {
    this.files = process.env.SHARD ? ["b.test.js"] : pick(filter);
    work(this.files);
  },
  state: { getFiles: () => [] },
  async close() {}
});
"""


class DailySuite:
    """Two test files where `owner` in the second file covers `copy` in the first."""

    def __init__(self, root: Path, runner: str) -> None:
        self.root, self.runner = root, runner
        package = root / "node_modules" / runner
        (package / "bin").mkdir(parents=True)
        (package / "bin/jest.js").write_text(WORKERS + JEST)
        (package / "node.js").write_text(WORKERS + VITEST)
        (root / "b.test.js").write_text("copy passed\nown passed\n")
        (root / "c.test.js").write_text("owner passed\n")
        (root / "helper.js").write_text("exports.checks = 2;\n")
        self.copy, self.own, self.owner = (
            f"{runner}#b.test.js/copy@1",
            f"{runner}#b.test.js/own@1",
            f"{runner}#c.test.js/owner@1",
        )
        (root / "daily.json").write_text(self.plan(self.copy))

    def plan(self, *dropped: str, **more: object) -> str:
        """Leave out tests that `owner` covers.

        Returns:
            The text of the plan for the files as they are now.
        """
        digests = {
            name: hashlib.sha256((self.root / name).read_bytes()).hexdigest() for name in ("b.test.js", "c.test.js")
        }
        sources = {self.copy: digests["b.test.js"], self.own: digests["b.test.js"], self.owner: digests["c.test.js"]}
        opened = {name: OpenedFiles.digest(self.root, name) for name in ("helper.js", OpenedFiles.rule)}
        covers = {test: [self.owner] for test in dropped}
        plan = {"version": 1, "recorded": 1, "sources": sources, "opened": opened, "dropped": covers}
        return DailyPlan.encode(plan | more)

    def run(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        """Start the daily run.

        Returns:
            The finished launcher.
        """
        command = ["node", str(Watch.plugin_folder() / "run.cjs"), self.runner, "--daily", "daily.json", "--", *args]
        settings = dict(os.environ, PLUGIN=str(Watch.plugin_folder()), **env)
        return subprocess.run(command, cwd=self.root, env=settings, capture_output=True, text=True, timeout=30)


@pytest.fixture(params=["jest", "vitest"])
def suite(tmp_path: Path, request: pytest.FixtureRequest) -> DailySuite:
    """Build the suite for each runner that gives every file its own worker."""
    return DailySuite(tmp_path, request.param)


def test_a_covering_test_in_another_file_leaves_its_copy_out(suite: DailySuite) -> None:
    result = suite.run()
    assert result.returncode == 0, result.stderr
    assert "lesstests: 2 ran, 1 left out, 0 new or changed" in result.stdout


def test_a_covering_test_may_pass_on_a_retry(suite: DailySuite) -> None:
    result = suite.run(owner="retried")
    assert result.returncode == 0, result.stderr
    assert "2 ran, 1 left out, 0 new or changed" in result.stdout


@pytest.mark.parametrize("change", ["owner", "copy", "gone", "filter", "no list"])
def test_a_copy_runs_when_its_covering_file_does_not_run_unchanged(suite: DailySuite, change: str) -> None:
    args, env = [], {}
    if change == "owner":
        (suite.root / "c.test.js").write_text("owner passed\nmore passed\n")
    elif change == "copy":
        (suite.root / "b.test.js").write_text("copy passed\nown passed\nmore passed\n")
    elif change == "gone":
        (suite.root / "c.test.js").unlink()
    elif change == "filter":
        args = ["b.test.js"]
    else:
        env = {"NO_LIST": "1"}
    result = suite.run(*args, **env)
    assert result.returncode == 0, result.stderr
    assert "0 left out" in result.stdout


def test_a_copy_runs_when_a_helper_of_its_covering_file_changed(suite: DailySuite) -> None:
    # The file of the covering test stays the same, but the test can check less than before.
    (suite.root / "helper.js").write_text("exports.checks = 1;\n")
    result = suite.run()
    assert result.returncode == 0, result.stderr
    assert "since helper.js changed" in result.stdout
    assert "3 ran, 0 left out" in result.stdout


def test_a_file_can_have_all_its_tests_left_out(suite: DailySuite) -> None:
    (suite.root / "daily.json").write_text(suite.plan(suite.copy, suite.own))
    result = suite.run()
    assert result.returncode == 0, result.stderr
    assert "1 ran, 2 left out" in result.stdout


@pytest.mark.parametrize("turn", ["copy", "own"])
def test_only_the_test_whose_turn_it_is_comes_back(
    suite: DailySuite, monkeypatch: pytest.MonkeyPatch, turn: str
) -> None:
    """Requirement: Taking turns also works for a test that a test in another file covers."""
    (suite.root / "daily.json").write_text(suite.plan(suite.copy, suite.own, version=2, rotate=3))
    for day in range(1, 29):
        monkeypatch.setenv(Rotation.VARIABLE, f"2026-06-{day:02}")
        due = [test for test in (suite.copy, suite.own) if Rotation(3).due(test)]
        if due == [getattr(suite, turn)]:
            break
    else:
        pytest.fail("With 3 workdays these ids share every turn. Change a title.")
    result = suite.run()
    assert result.returncode == 0, result.stderr
    assert "2 ran, 1 left out, 0 new or changed" in result.stdout
    assert "1 of these ran because it was their turn" in result.stdout

    # The returned test really ran, and the other one still leans on the covering test.
    assert suite.run(**{turn: "failed"}).returncode == 1
    left = {"copy": "own", "own": "copy"}[turn]
    assert suite.run(**{left: "failed"}).returncode == 0
    assert f"{suite.owner} failed" in suite.run(owner="failed").stderr


def test_a_jest_file_without_marks_still_fails(tmp_path: Path) -> None:
    result = DailySuite(tmp_path, "jest").run(NO_MARKS="b.test.js")
    assert result.returncode == 1
    assert "No test marks for" in result.stderr


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"owner": "failed"}, "failed"),
        ({"owner": "skipped"}, "skipped"),
        ({"RENAME": "c.test.js"}, "did not run"),
        ({"EDIT": "c.test.js"}, "changed during the run"),
    ],
)
def test_a_left_out_copy_ends_red_with_the_covering_test(suite: DailySuite, env: dict[str, str], reason: str) -> None:
    result = suite.run(**env)
    assert result.returncode == 1
    assert "1 left out" in result.stdout
    assert f"{suite.owner} {reason}" in result.stderr


def test_a_vitest_shard_only_trusts_its_own_file(tmp_path: Path) -> None:
    result = DailySuite(tmp_path, "vitest").run(SHARD="1")
    assert result.returncode == 0, result.stderr
    assert "2 ran, 0 left out" in result.stdout


@pytest.mark.parametrize("flag", ["--watch", "--watchAll"])
def test_daily_refuses_watch_mode(suite: DailySuite, flag: str) -> None:
    result = suite.run(flag)
    assert result.returncode == 1 and "Remove --watch" in result.stderr
    assert "ran" not in result.stdout
