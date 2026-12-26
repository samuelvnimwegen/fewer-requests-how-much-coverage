import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest

from lesstests.suite.watch import Watch

# Reproduce Deno's parent and step reports without installing a runtime or a service.
DENO = r"""#!/usr/bin/env node
const fs = require("node:fs");
// Deno's Node compatibility layer also applies the append mode to an existing file.
const append = fs.appendFileSync;
fs.appendFileSync = (path, data, options) => {
  append(path, data, options);
  if (path === process.env.LESSTESTS_EXCHANGES) fs.chmodSync(path, options?.mode ?? 0o666);
};
const args = process.argv;
const file = args.at(-1);
const tests = [];
globalThis.Deno = {test(test) { tests.push(test) }};
let unload;
globalThis.addEventListener = (name, fn) => { if (name === "unload") unload = fn };
require(args[args.indexOf("--preload") + 1]);
const title = "same > name";
Deno.test.ignore("ignored", () => {});
let attempt = 0;
Deno.test(title, {retry: 1}, async t => {
  fs.appendFileSync("ran", "first\n");
  if (!(attempt++)) throw Error("retry");
  if (process.env.LESSTESTS_FETCH) {
    const handle = require(process.env.LESSTESTS_FETCH)(() => new Response("ok"));
    await handle(new Request("http://localhost/pets"));
  }
  await t.step("child", () => {});
});
Deno.test({name: title, fn() { fs.appendFileSync("ran", "second\n") }});
async function main() {
  const failed = file.endsWith("fail.ts");
  let xml = '<testsuites errors="0">';
  for (const test of tests) {
    const t = {step: async (_, fn) => { fn(); return !failed }};
    try { await test.fn(t) } catch (error) {
      if (!test.retry) throw error;
      await test.fn(t);
    }
    const name = file.endsWith("wrong.ts") ? "wrong" : "same &gt; name";
    xml += '<testcase name="' + name + '" classname="../deno-register.cjs">';
    if (failed && test.retry) xml += '<failure message="step failed"/>';
    xml += '</testcase>';
    if (test.retry) xml += '<testcase name="child" classname="../deno.cjs"></testcase>';
  }
  unload();
  if (!file.endsWith("cut.ts")) xml += "</testsuites>";
  fs.writeFileSync(args[args.indexOf("--junit-path") + 1], xml);
  if (failed) process.exitCode = 1;
}
main();
"""


@pytest.fixture
def deno(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    if not shutil.which("node") or os.name == "nt":
        pytest.skip("Needs Node and a POSIX executable")
    script = tmp_path / "deno"
    script.write_text(DENO)
    script.chmod(0o700)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    Path("api.ts").touch()
    return ["node", str(Watch.plugin_folder() / "run.cjs"), "deno"]


def test_deno_selects_one_duplicate_and_keeps_steps_inside_parent(deno: list[str]) -> None:
    subprocess.run([*deno, "--in-process", "run", "--", "api.ts"], check=True, timeout=10)
    assert Path("run/exchanges.jsonl").stat().st_size > 0
    assert stat.S_IMODE(Path("run/exchanges.jsonl").stat().st_mode) == 0o600
    rows = [json.loads(line) for line in Path("run/marks.jsonl").read_text().splitlines()]
    first, second = [f"deno#api.ts/same%20%3E%20name@{n}" for n in (1, 2)]
    assert [row["test"] for row in rows] == [first, first, second]
    assert [row["outcome"] for row in rows] == ["failed", "passed", "passed"]
    Path("ran").write_text("")
    Path("pick").write_text(second + "\n")
    subprocess.run([*deno, "--file", "pick", "--report", "out.xml", "--", "api.ts"], check=True, timeout=10)
    assert Path("ran").read_text() == "second\n"
    assert [row.attrib["name"] for row in ElementTree.parse("out.xml").iter("testcase")] == [second.split("#")[1]]
    for file in [Path("out.xml"), *Path("run").iterdir()]:
        assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_deno_failed_step_overrides_successful_callback(deno: list[str]) -> None:
    Path("fail.ts").touch()
    result = subprocess.run([*deno, "--in-process", "run", "--", "fail.ts"], timeout=10)
    assert result.returncode == 1
    rows = [json.loads(line) for line in Path("run/marks.jsonl").read_text().splitlines()]
    assert [row["outcome"] for row in rows] == ["failed", "failed", "passed"]
    assert "complete" in Path("run/marks.jsonl.status").read_text()


@pytest.mark.parametrize("file", ["cut.ts", "wrong.ts", "api.ts", "--parallel"])
def test_deno_requires_distinct_files_and_complete_reports(deno: list[str], file: str) -> None:
    if not file.startswith("--"):
        Path(file).touch()
    result = subprocess.run([*deno, "--in-process", "run", "--", "api.ts", file], timeout=10)
    assert result.returncode
    if file in ("cut.ts", "wrong.ts"):
        assert Path("run/marks.jsonl.status").read_text() == "started\n"
    else:
        assert not Path("run").exists()


def test_deno_checks_inputs_before_opening_marks(deno: list[str]) -> None:
    Path("saved").write_text("keep\n")
    result = subprocess.run([*deno, "--marks", "saved", "--", "api.ts", "api.ts"], timeout=10)
    assert result.returncode
    assert Path("saved").read_text() == "keep\n"
    assert not Path("saved.status").exists()


def test_an_old_deno_names_the_needed_version(deno: list[str]) -> None:
    """Requirement: Deno before 2.4 has no --preload and stops before any test."""
    script = "#!/usr/bin/env node\nconsole.error(\"unexpected argument '--preload'\"); process.exit(1);\n"
    Path("deno").write_text(script)
    result = subprocess.run([*deno, "--in-process", "run", "--", "api.ts"], timeout=10, capture_output=True, text=True)
    assert result.returncode and "Deno 2.4 or newer" in result.stderr
