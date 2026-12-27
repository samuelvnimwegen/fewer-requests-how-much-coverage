import json
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.watch import SuiteJoin, Watch

RUN = str(Watch.plugin_folder() / "run.cjs")
KEPT, COPY = "mocha#test%2Fkept.js/kept@1", "mocha#test%2Fapi.js/copy@1"

# Two test files, so the covering test lives in another file than the test that stays out.
MOCHA = """
const path = require("node:path");
const runner = new (require("node:events").EventEmitter)();
const tests = ["kept", "copy"].map(name => ({
  file: path.resolve("test", name === "kept" ? "kept.js" : "api.js"),
  titlePath: () => [name], retriedTest: () => null }));
const suite = runner.suite = { tests, suites: [] };
new (require(process.argv.at(-1)))(runner);
runner.emit("start");
runner.emit("suite", suite);
for (const test of suite.tests) {
  runner.emit("test", test);
  runner.emit("pass", test);
}
runner.emit("suite end", suite);
runner.emit("end");
"""
FILES = {
    "node_modules/mocha/bin/mocha.js": MOCHA,
    "node_modules/installed/index.js": "",
    "package.json": '{"main": "app.js", "scripts": {"start": "node app.js"}, "mocha": {"require": ["./tools/ready"]}}',
    "tools/ready.js": "",
    "app.js": 'require("./shared"); require("./db")',
    "shared.js": "",
    "db.js": "",
    "support/outside.js": 'module.exports = require("./further");',
    "support/further.js": "",
    "test/kept.js": "",
    "test/api.js": """
const app = require("../app"), shared = require('../shared');
import users from "installed";
import { value } from "./lib/helper.js";
const outside = require("../support/outside");
fs.readFileSync(path.join(__dirname, "files", "rows.sql"));
""",
    "test/lib/helper.ts": 'export * from "./deeper";',
    "test/lib/deeper.ts": "",
    "test/lib/loose.js": "",
    "test/data/users.json": "[1]",
    "test/data/users.yml": "a: 1",
    "test/files/rows.sql": "select 1",
    "test/files/unnamed.sql": "select 1",
    "test/hooks.js": 'before(() => login());\nit("other", () => {});',
    "test/other.js": 'it("other", () => {});',
}


def _write(folder: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _record(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not shutil.which("node"):
        pytest.skip("Node is not installed")
    monkeypatch.chdir(folder)
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    subprocess.run(["node", RUN, "mocha", "--marks", "marks.jsonl"], check=True, timeout=60)
    join = SuiteJoin.read(folder / "marks.jsonl")
    plan = {
        "version": 1,
        "recorded": int(time.time()),
        "sources": {mark.test: mark.source for mark in join.marks},
        "dropped": {COPY: [KEPT]},
        "opened": join.opened,
    }
    (folder / "daily.json").write_text(DailyPlan.encode(plan))


def _daily(capsys: pytest.CaptureFixture[str]) -> tuple[bool, str]:
    """Run the plan and check it. Both must agree on whether the copy stays out."""
    output = subprocess.check_output(["node", RUN, "mocha", "--daily", "daily.json"], text=True, timeout=60)
    left_out = "1 ran, 1 left out" in output
    assert left_out or "2 ran, 0 left out, 2 new or changed" in output
    code = 0
    try:
        main(["daily", "--check", "daily.json"])
    except SystemExit as stop:
        code = stop.code
    assert code == int(not left_out), capsys.readouterr().out
    return left_out, output


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("test/lib/helper.ts", "changed"),
        ("test/lib/deeper.ts", "changed"),
        ("test/lib/loose.js", None),
        ("test/data/users.json", "[2]"),
        ("test/data/users.yml", "a: 2"),
        ("test/data/more.csv", "1"),
        ("test/files/rows.sql", "select 2"),
        ("test/hooks.js", "before(() => {});"),
        ("support/outside.js", "changed"),
        ("support/further.js", "changed"),
        ("tools/ready.js", "changed"),
        ("package.json", '{"mocha": {"timeout": 1}}'),
        (".mocharc.yml", "timeout: 1"),
    ],
)
def test_a_changed_helper_brings_back_the_tests(
    name: str, text: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: a daily run never leaves out a test while something that only the tests use has changed."""
    _write(tmp_path, FILES)
    _record(tmp_path, monkeypatch)
    if text is None:
        (tmp_path / name).unlink()
    else:
        _write(tmp_path, {name: text})
    left_out, output = _daily(capsys)
    assert not left_out
    assert "All tests run, since" in output


def test_the_application_and_other_tests_keep_the_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: the tests are there for changes of the application, so such a change brings back nothing."""
    _write(tmp_path, FILES)
    _record(tmp_path, monkeypatch)
    assert _daily(capsys)[0]
    package = json.loads(FILES["package.json"]) | {"scripts": {"start": "node ./app.js"}}
    changes = {"app.js": "changed", "shared.js": "changed", "db.js": "changed", "package.json": json.dumps(package)}
    _write(tmp_path, {**changes, "test/other.js": "", "test/new.js": "", "test/files/unnamed.sql": "", "README.md": ""})
    assert _daily(capsys)[0]


@pytest.mark.parametrize(
    "load",
    [
        'require("./gone")',
        "require(name)",
        'import x from "not-installed"',
        "require(`./${x}`)",
        "require(process.env.OTHER)",
        "require(process.env.LESSTESTS_FETCH + name)",
        "require(process.env.LESSTESTS_FETCH)(app.fetch); require(name)",
        "import {\n  a, // One\n} from './gone'",
        'import type { A } from "./gone"',
        'import type A from "./gone"',
        'import a, * as b from "./gone"',
        'import a /* one */ from "./gone"',
        'export * from"./gone"',
        'import {a}from"./gone"',
    ],
)
def test_an_import_that_nobody_can_follow_keeps_the_tests_in(
    load: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: an unknown import in a helper brings back every test, and in a test file the tests of that file."""
    _write(tmp_path, {**FILES, "test/lib/deeper.ts": load})
    _record(tmp_path, monkeypatch)
    left_out, output = _daily(capsys)
    assert not left_out
    assert "test/lib/deeper.ts" in output

    (tmp_path / "marks.jsonl").unlink()
    (tmp_path / "marks.jsonl.status").unlink()
    _write(tmp_path, {"test/lib/deeper.ts": "", "test/api.js": load})
    subprocess.run(["node", RUN, "mocha", "--marks", "marks.jsonl"], check=True, timeout=60)
    sources = {mark.test: mark.source for mark in SuiteJoin.read(tmp_path / "marks.jsonl").marks}
    assert sources[COPY] is None
    assert sources[KEPT]


@pytest.mark.parametrize("name", ["process.env.LESSTESTS_FETCH", "process.env.LESSTESTS_FETCH!"])
def test_the_fetch_wrapper_of_the_guide_keeps_the_plan(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: the line that the guide asks for in a test helper does not turn the daily plan off."""
    wrapper = f"\nif (process.env.LESSTESTS_FETCH) {{\n  app.fetch = require({name})(app.fetch);\n}}\n"
    _write(tmp_path, {**FILES, "test/api.js": FILES["test/api.js"] + wrapper, "test/lib/deeper.ts": wrapper})
    _record(tmp_path, monkeypatch)
    assert _daily(capsys)[0]


@pytest.mark.parametrize(
    "text",
    [
        'const spans = [0, 11]; // Spans from "Master" into the text',
        "it('reads a user from \"cache\"', () => {});",
        "/* Copied from 'elsewhere'. */",
    ],
)
def test_the_word_from_in_a_comment_or_title_is_no_import(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: one word in a comment does not turn the daily plan off for a whole test file."""
    _write(tmp_path, {**FILES, "test/api.js": FILES["test/api.js"] + text, "test/lib/deeper.ts": text})
    _record(tmp_path, monkeypatch)
    assert _daily(capsys)[0]


def test_an_edit_during_the_recording_is_no_recorded_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: the plan holds the files from before the run, since the tests loaded those."""
    late = 'require("node:fs").writeFileSync("test/lib/helper.ts", "edited");' + MOCHA
    _write(tmp_path, {**FILES, "node_modules/mocha/bin/mocha.js": late})
    _record(tmp_path, monkeypatch)
    _write(tmp_path, {"node_modules/mocha/bin/mocha.js": MOCHA})
    assert not _daily(capsys)[0]
