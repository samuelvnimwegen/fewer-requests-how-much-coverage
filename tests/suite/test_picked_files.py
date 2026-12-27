"""A run of a list must load only the test files that the list names, and change nothing else."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.watch import Watch

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")

# A line of a test file is one test. The word after it names a file that must load before it, or is empty.
WORKERS = r"""
const fs = require("node:fs"), path = require("node:path");
const Marks = require(path.join(process.env.PLUGIN, "marks.cjs"));
const all = () => fs.readdirSync(".").filter(name => name.endsWith(".test.js")).sort();
const work = files => {
  const loaded = [];
  for (const file of files) {
    loaded.push(file);
    fs.appendFileSync("loaded", file + " ");
    const marks = new Marks();
    for (const line of fs.readFileSync(file, "utf8").split("\n").filter(Boolean)) {
      const [title, needs] = line.split(" "), test = {};
      if (!marks.select(test, path.resolve(file), [title])) continue;
      const passed = !needs || loaded.includes(needs);
      marks.start(test);
      marks.end(test, passed ? "passed" : "failed");
      if (!passed) process.exitCode = 1;
    }
    marks.write();
  }
};
"""
JEST = r"""
const args = process.argv.slice(2), only = args.filter(arg => arg.endsWith(".test.js"));
(async () => {
  let files = (only.length ? only : all()).map(file => path.resolve(file));
  const filter = args.findLast(arg => arg.startsWith("--filter="))?.slice(9) || process.env.OWN_FILTER;
  if (filter) {
    const { filtered } = await require(path.resolve(filter))(files);
    const wanted = new Set(filtered.map(item => process.env.OLD_JEST ? item.test : item));
    files = files.filter(file => wanted.has(file));
  }
  if (!files.length && !args.includes("--passWithNoTests")) process.exitCode = 1;
  work(files.map(file => path.basename(file)));
})();
"""
CONFIG = r"""
exports.readInitialOptions = async () => ({ config: process.env.OWN_FILTER ? { filter: process.env.OWN_FILTER } : {} });
"""
VITEST = r"""
const find = filter => all().filter(file =>
  !filter.length || filter.some(part => path.resolve(file).includes(part.replace(/:\d+$/, ""))));
exports.parseCLI = ([, , ...args]) => ({ filter: args.filter(arg => arg.includes(".test.js")), options: {} });
exports.createVitest = async () => ({
  projects: [{ config: {} }],
  config: {},
  async getRelevantTestSpecifications(filter) {
    if (process.env.OWN_FILTER) throw Error("No list");
    return find(filter).map(file => ({ moduleId: path.resolve(file) }));
  },
  async start(filter) { work(find(filter)); },
  state: { getFiles: () => [] },
  async close() {}
});
"""


class PickedSuite:
    """Three test files, where a test of the second needs that the first was loaded."""

    def __init__(self, root: Path, runner: str) -> None:
        self.root, self.runner = root, runner
        modules = root / "node_modules"
        for name, text in {
            "jest/bin/jest.js": WORKERS + JEST,
            "jest/index.js": "",
            "@jest/core/index.js": "",
            "jest-config/index.js": CONFIG,
            "vitest/node.js": WORKERS + VITEST,
        }.items():
            (modules / name).parent.mkdir(parents=True, exist_ok=True)
            (modules / name).write_text(text)
        (root / "own.js").write_text(
            "module.exports = paths => ({ filtered: paths.flatMap(test => [test, { test }]) });"
        )
        (root / "a.test.js").write_text("one\n")
        (root / "b.test.js").write_text("free\nneedy a.test.js\n")
        (root / "c.test.js").write_text("last\n")

    def run(self, *picked: str, args: tuple[str, ...] = (), **env: str) -> subprocess.CompletedProcess[str]:
        """Run a list of tests, each written as `file/title`.

        Returns:
            The finished launcher.
        """
        (self.root / "loaded").write_text("")
        (self.root / "pick").write_text("".join(f"{self.runner}#{test}@1\n" for test in picked))
        run = str(Watch.plugin_folder() / "run.cjs")
        command = ["node", run, self.runner, "--file", "pick", "--report", "report.xml", "--", *args]
        settings = dict(os.environ, PLUGIN=str(Watch.plugin_folder()), **env)
        return subprocess.run(command, cwd=self.root, env=settings, capture_output=True, text=True, timeout=30)

    @property
    def loaded(self) -> str:
        """The test files that the last run loaded."""
        return (self.root / "loaded").read_text().strip()


@pytest.fixture(params=["jest", "vitest"])
def suite(tmp_path: Path, request: pytest.FixtureRequest) -> PickedSuite:
    """Build the suite for each runner that loads a test file on its own."""
    return PickedSuite(tmp_path, request.param)


@pytest.mark.parametrize("old", ["", "1"], ids=["new Jest", "old Jest"])
def test_only_the_files_of_the_list_load(suite: PickedSuite, old: str) -> None:
    result = suite.run("c.test.js/last", "b.test.js/free", OLD_JEST=old)
    assert result.returncode == 0, result.stderr
    assert suite.loaded == "b.test.js c.test.js"


def test_a_test_that_needs_a_left_out_file_is_red(suite: PickedSuite) -> None:
    result = suite.run("b.test.js/needy")
    assert result.returncode == 1 and "<failure/>" in (suite.root / "report.xml").read_text()
    result = suite.run("b.test.js/needy", "a.test.js/one")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("gone", ["renamed", "same file twice"])
def test_every_file_loads_when_a_picked_file_is_not_clear(suite: PickedSuite, gone: str) -> None:
    if gone == "renamed":
        (suite.root / "c.test.js").rename(suite.root / "d.test.js")
    else:
        (suite.root / "c.test.js").unlink()
        (suite.root / "c.test.js").symlink_to("b.test.js")
    result = suite.run("b.test.js/free", "c.test.js/last")
    assert result.returncode == 1 and "did not report exactly the picked tests" in result.stderr
    assert suite.loaded.startswith("a.test.js b.test.js")


def test_a_user_filter_can_still_leave_a_picked_file_out(suite: PickedSuite) -> None:
    result = suite.run("b.test.js/free", args=("a.test.js", "c.test.js"))
    assert result.returncode == 1 and "did not report exactly the picked tests" in result.stderr
    result = suite.run("b.test.js/free", "c.test.js/last", args=("a.test.js", "c.test.js"))
    assert result.returncode == 1 and "did not report exactly the picked tests" in result.stderr
    result = suite.run("c.test.js/last", args=("a.test.js", "c.test.js"))
    assert (result.returncode, suite.loaded) == (0, "c.test.js"), result.stderr


def test_every_file_loads_next_to_a_filter_of_the_project(suite: PickedSuite) -> None:
    result = suite.run("b.test.js/free", OWN_FILTER="./own.js")
    assert (result.returncode, suite.loaded) == (0, "a.test.js b.test.js c.test.js"), result.stderr


def test_a_jest_filter_in_the_command_stays(tmp_path: Path) -> None:
    suite = PickedSuite(tmp_path, "jest")
    result = suite.run("b.test.js/free", args=("--filter=./own.js",))
    assert (result.returncode, suite.loaded) == (0, "a.test.js b.test.js c.test.js"), result.stderr


def test_a_vitest_filter_by_line_stays(tmp_path: Path) -> None:
    suite = PickedSuite(tmp_path, "vitest")
    result = suite.run("b.test.js/free", args=("a.test.js:1", "b.test.js:1"))
    assert (result.returncode, suite.loaded) == (0, "a.test.js b.test.js"), result.stderr
