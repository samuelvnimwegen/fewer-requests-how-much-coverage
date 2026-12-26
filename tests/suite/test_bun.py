import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest

from lesstests.suite.watch import SuiteJoin, Watch

# Exercise the real launcher and preload with just the Bun hook contract.
BUN = r"""#!/usr/bin/env node
const fs = require("node:fs");
const assert = require("node:assert/strict");
const Module = require("node:module");
const load = Module._load;
let around, done;
Module._load = function (name, ...args) {
  if (name !== "bun:test") return load.call(this, name, ...args);
  return { aroundEach(fn) { around = fn }, afterAll(fn) { done = fn } };
};
const args = process.argv;
assert(args.includes("--max-concurrency=1"));
const filepath = args.at(-1);
assert.equal(process.env.LESSTESTS_SOURCE, filepath);
const { performance } = require("node:perf_hooks");
const ticks = performance.now.bind(performance);
let frozen = false;
performance.now = () => frozen ? 0 : ticks();
require(args[args.indexOf("--preload") + 1]);
const handle = require(process.env.LESSTESTS_FETCH || "node:path");
async function main() {
  let skipped = 0;
  for (const id of ["one", "two"]) {
    const task = { id, file: {filepath}, suite: {name: "a/b", suite: {name: "group"}}, name: "same.*" };
    for (let i = 0; i <= 1; i++) {
      task.result = { retryCount: i };
      const ctx = {task, skip() { skipped++; task.result.state = "skip" }};
      await around(async () => {
        frozen = filepath.endsWith("fake.ts");
        fs.appendFileSync("ran", id + "\n");
        if (process.env.LESSTESTS_EXCHANGES) {
          await handle(() => new Response(null))(new Request("http://local/" + id + i));
        }
        task.result.state = id === "one" && !i ? "fail" : "pass";
        if (id === "one") frozen = false;
      }, ctx);
      if (task.result.state !== "fail") break;
    }
  }
  done();
  const xml = args.find(arg => arg.startsWith("--reporter-outfile=")).split("=")[1];
  const count = filepath.endsWith("wrong.ts") ? 3 : 2;
  fs.writeFileSync(xml, '<testsuites tests="' + count + '" failures="0" skipped="' + skipped + '">' +
    (filepath.endsWith("cut.ts") ? "" : "</testsuites>"));
}
main();
"""


@pytest.fixture
def bun(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    if not shutil.which("node") or os.name == "nt":
        pytest.skip("Needs Node and a POSIX executable")
    script = tmp_path / "bun"
    script.write_text(BUN)
    script.chmod(0o700)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    Path("api.ts").touch()
    return ["node", str(Watch.plugin_folder() / "run.cjs"), "bun"]


def test_bun_fake_timers_keep_each_request_in_its_test(bun: list[str]) -> None:
    """Bun's fake timers also stop `performance.now`, and a test can leave them on."""
    Path("fake.ts").touch()
    subprocess.run([*bun, "--in-process", "run", "--", "fake.ts"], check=True, timeout=10)
    recording = SuiteJoin.read(Path("run/marks.jsonl")).run_folder(Path("run"))
    first, second = [f"bun#fake.ts/group/a%2Fb/same.*@{n}" for n in (1, 2)]
    assert [(call.test, call.target) for call in recording.calls] == [(first, "/one1"), (second, "/two0")]
    Path("pick").write_text(second + "\n")
    subprocess.run([*bun, "--file", "pick", "--", "fake.ts"], check=True, timeout=10)


def test_bun_attempts_and_exact_duplicate_selection(bun: list[str]) -> None:
    subprocess.run([*bun, "--in-process", "run", "--", "api.ts"], check=True, timeout=10)
    rows = [json.loads(line) for line in Path("run/marks.jsonl").read_text().splitlines()]
    first, second = [f"bun#api.ts/group/a%2Fb/same.*@{n}" for n in (1, 2)]
    assert [row["test"] for row in rows] == [first, first, second]
    assert [row["outcome"] for row in rows] == ["failed", "passed", "passed"]
    assert len(Path("run/exchanges.jsonl").read_text().splitlines()) == 3
    Path("ran").write_text("")
    Path("pick").write_text(second + "\n")
    subprocess.run([*bun, "--file", "pick", "--report", "out.xml", "--", "api.ts"], check=True, timeout=10)
    assert Path("ran").read_text() == "two\n"
    assert [row.attrib["name"] for row in ElementTree.parse("out.xml").iter("testcase")] == [second.split("#")[1]]
    for file in [Path("out.xml"), *Path("run").iterdir()]:
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


@pytest.mark.parametrize("file", ["cut.ts", "wrong.ts", "api.ts"])
def test_bun_requires_each_file_once_and_complete(bun: list[str], file: str) -> None:
    Path(file).touch()
    result = subprocess.run([*bun, "--in-process", "run", "--", "api.ts", file], timeout=10)
    assert result.returncode
    if file == "api.ts":
        assert not Path("run").exists()
    else:
        assert Path("run/marks.jsonl.status").read_text() == "started\n"


def test_an_old_bun_names_the_needed_version(bun: list[str]) -> None:
    """Requirement: Bun before 1.5 has no aroundEach and fails while it loads the helper."""
    script = Path("bun")
    script.write_text(script.read_text().replace("aroundEach(fn) { around = fn }, ", ""))
    result = subprocess.run([*bun, "--in-process", "run", "--", "api.ts"], timeout=10, capture_output=True, text=True)
    assert result.returncode and "Use Bun 1.5 or newer" in result.stderr
