"""Check which files of Jest, Vitest and Mocha a daily plan follows from the settings, mocks and linked folders."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

import pytest

from lesstests.cli import main
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles
from lesstests.suite.watch import Watch

HELPERS = str(Watch.plugin_folder() / "helpers.cjs")
JEST, VITEST, MOCHA = "jest.config.js", "vitest.config.mts", ".mocharc.js"
APPLICATION = {"package.json": '{"main": "server.js"}', "server.js": 'require("./src/pets")', "src/pets.js": ""}


class Project:
    """A small project with one test file and the plan that helpers.cjs makes for it."""

    def __init__(self, runner: str, files: dict[str, str]) -> None:
        self.runner, self.test = runner, "test/api.test.js"
        self.write({**APPLICATION, "test/api.test.js": 'require("../src/pets");', **files})

    @staticmethod
    def write(files: dict[str, str]) -> None:
        for name, text in files.items():
            Path(name).parent.mkdir(parents=True, exist_ok=True)
            Path(name).write_text(text)

    @staticmethod
    def node(script: str) -> str:
        code = f"const {{ Helpers, edited }} = require({json.dumps(HELPERS)});" + script
        return subprocess.check_output(["node", "-e", code], text=True, timeout=60).strip()

    def plan(self, *args: str, during: str = "") -> dict[str, str]:
        """Record the files. The script stands for the time in which the suite runs.

        Returns:
            The names in the plan with their hashes.
        """
        kept, copy = (f"{self.runner}#{quote(self.test, safe='')}/{name}@1" for name in ("kept", "copy"))
        digest = OpenedFiles.digest(".", "unused")
        Path("marks.jsonl").write_text("".join(json.dumps({"test": t, "source": digest}) + "\n" for t in (kept, copy)))
        start = f"const helpers = new Helpers('{self.runner}', {json.dumps(args)});{during};"
        row = self.node(f"{start}console.log(helpers.add('marks.jsonl'))")
        self.opened = json.loads(row.splitlines()[0])["opened"]
        plan = {"version": 1, "recorded": int(time.time()), "sources": {kept: digest, copy: digest}}
        Path("daily.json").write_text(DailyPlan.encode({**plan, "dropped": {copy: [kept]}, "opened": self.opened}))
        return self.opened

    def edited(self) -> str:
        """Ask the run and the check, which must agree."""
        found = self.node(f"console.log(edited(process.cwd(), {json.dumps(self.opened)}) || '')")
        assert bool(DailyPlan(Path("daily.json")).edited(Path.cwd())) == bool(found)
        return found


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if not shutil.which("node"):
        pytest.skip("Node is not installed")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    ("runner", "files", "name"),
    [
        (
            "jest",
            {
                JEST: 'module.exports = { ...require("./config/base") };',
                "config/base.js": 'module.exports = { setupFiles: ["<rootDir>/config/setup.js"] };',
            },
            "config/setup.js",
        ),
        (
            "jest",
            {
                JEST: 'const path = require("path");\n'
                'module.exports = { setupFiles: [path.join(__dirname, "config", "setup.js")] };'
            },
            "config/setup.js",
        ),
        (
            "jest",
            {
                JEST: 'const { resolve } = require("node:path");\nconst root = resolve(__dirname, "config");\n'
                'module.exports = { globalSetup: resolve(root, "start") };'
            },
            "config/start.js",
        ),
        ("jest", {JEST: "module.exports = { globalTeardown: `${__dirname}/config/stop.js` };"}, "config/stop.js"),
        ("jest", {JEST: 'module.exports = { preset: "./config/jest-preset.js" };'}, "config/jest-preset.js"),
        (
            "jest",
            {
                JEST: 'module.exports = { preset: "./tools/shared" };',
                "tools/shared/jest-preset.js": 'module.exports = { setupFiles: ["./setup.js"] };',
            },
            "tools/shared/setup.js",
        ),
        (
            "jest",
            {"package.json": '{"jest": {"rootDir": "src", "setupFilesAfterEnv": ["../ready.js"]}}'},
            "ready.js",
        ),
        ("jest", {JEST: 'module.exports = { testEnvironment: "./config/world.js" };'}, "config/world.js"),
        ("jest", {JEST: 'module.exports = { transform: { "\\\\.x$": "<rootDir>/config/x.js" } };'}, "config/x.js"),
        (
            "jest",
            {
                JEST: 'module.exports = { moduleNameMapper: { "^installed/(.*)$": "<rootDir>/fakes/$1" } };',
                "node_modules/installed/one.js": "",
                "test/api.test.js": 'require("installed/one");',
            },
            "fakes/one.js",
        ),
        (
            "vitest",
            {
                VITEST: 'import { mergeConfig } from "vitest/config";\nimport base from "./config/base";\n'
                "export default mergeConfig(base, {});",
                "config/base.ts": 'export default { test: { setupFiles: ["./config/setup.ts"] } };',
                "node_modules/vitest/index.js": "",
            },
            "config/setup.ts",
        ),
        (
            "vitest",
            {
                VITEST: 'import { dirname, join } from "node:path";\nimport { fileURLToPath } from "node:url";\n'
                "const here = dirname(fileURLToPath(import.meta.url));\n"
                'export default { test: { globalSetup: join(here, "config/start.ts") } };'
            },
            "config/start.ts",
        ),
        (
            "vitest",
            {
                "vitest.workspace.ts": 'export default [{ extends: "./config/unit.config.ts" }];',
                "config/unit.config.ts": 'export default { test: { setupFiles: "./setup.ts" } };',
            },
            "config/setup.ts",
        ),
        ("mocha", {".mocharc.json": '{"require": ["hooks"], "spec": "test"}'}, "hooks.js"),
        (
            "mocha",
            {
                MOCHA: 'module.exports = { ...require("./config/mocha") };',
                "config/mocha.js": 'module.exports = { require: "./config/hooks.js" };',
            },
            "config/hooks.js",
        ),
        ("jest", {"test/api.test.js": 'const real = jest.requireActual("../support/fake");'}, "support/fake.js"),
        ("jest", {"test/api.test.js": 'jest.mock("../support/fake");'}, "support/fake.js"),
        ("vitest", {"test/api.test.js": 'await vi.importActual<Fake>("../support/fake");'}, "support/fake.ts"),
        ("vitest", {"test/api.test.js": 'vi.mock(import("../support/fake"));'}, "support/fake.ts"),
        (
            "jest",
            {"test/api.test.js": 'const load = createRequire(__filename);\nload("../support/fake");'},
            "support/fake.js",
        ),
        (
            "jest",
            {"test/api.test.js": 'require("node:module").createRequire(__filename)("../support/fake");'},
            "support/fake.js",
        ),
        ("jest", {"test/api.test.js": 'fs.readFileSync("fixtures/pets.json");'}, "fixtures/pets.json"),
        ("mocha", {"test/api.test.js": 'read(path.join(__dirname, "../fixtures/pets.sql"));'}, "fixtures/pets.sql"),
        (
            "vitest",
            {
                "test/api.test.js": 'import * as path from "node:path";\n'
                'read(path.join(import.meta.dirname, "..", "fixtures", "pets.txt"));'
            },
            "fixtures/pets.txt",
        ),
        (
            "jest",
            {
                "test/api.test.js": 'require("./load");',
                "test/load.js": "const { join } = require('path');\nread(join('fixtures', 'pets.json'));",
            },
            "fixtures/pets.json",
        ),
        ("jest", {}, "babel.config.js"),
        ("jest", {}, ".babelrc"),
        ("jest", {"babel.config.json": '{"plugins": ["./babel/values.js"]}'}, "babel/values.js"),
        ("jest", {"package.json": '{"babel": {"plugins": ["./babel/values.js"]}}'}, "babel/values.js"),
        ("mocha", {}, ".babelrc.json"),
        ("vitest", {}, ".env.test"),
        ("vitest", {"test/api.test.js": 'toMatchFileSnapshot("../golden/pets.html");'}, "golden/pets.html"),
        (
            "vitest",
            {"test/api.test.js": 'readFileSync(new URL("../golden/pets.sql", import.meta.url));'},
            "golden/pets.sql",
        ),
        (
            "vitest",
            {
                VITEST: 'import path from "node:path";\nexport default { resolve: { alias: '
                '{ "@kit": path.resolve(import.meta.dirname, "support") } } };',
                "test/api.test.js": 'import { one } from "@kit/values.js";',
            },
            "support/values.js",
        ),
        (
            "vitest",
            {
                VITEST: "export default { resolve: { alias: "
                '[{ find: "@kit", replacement: fileURLToPath(new URL("./support", import.meta.url)) }] } };',
                "test/api.test.js": 'import { one } from "@kit/values.js";',
            },
            "support/values.js",
        ),
        (
            "vitest",
            {
                "package.json": '{"main": "server.js", "imports": {"#kit/*": {"default": "./support/*"}}}',
                "test/api.test.js": 'import { one } from "#kit/values.js";',
            },
            "support/values.js",
        ),
        ("vitest", {VITEST: 'export default { test: { root: "./src" } };'}, "src/__mocks__/cookie.js"),
        (
            "jest",
            {
                JEST: 'module.exports = { projects: ["<rootDir>/jest.unit.js"] };',
                "jest.unit.js": 'module.exports = { setupFiles: ["<rootDir>/config/setup.js"] };',
            },
            "config/setup.js",
        ),
        (
            "jest",
            {
                JEST: 'module.exports = { projects: ["<rootDir>/tools/unit.js"] };',
                "tools/unit.js": 'module.exports = { ...require("./parts") };',
                "tools/parts.js": 'module.exports = { rootDir: "..", setupFiles: ["<rootDir>/config/setup.js"] };',
            },
            "config/setup.js",
        ),
        (
            "mocha",
            {
                ".mocharc.json": '{"extends": "./.mocharc.base.json"}',
                ".mocharc.base.json": '{"require": ["./config/setup.js"]}',
            },
            "config/setup.js",
        ),
        (
            "vitest",
            {
                VITEST: 'export default { test: { projects: [{ extends: "./vite.base.ts" }] } };',
                "vite.base.ts": 'export default { test: { setupFiles: ["./config/setup.ts"] } };',
            },
            "config/setup.ts",
        ),
        (
            "jest",
            {
                JEST: "const path = require('path');\n"
                "module.exports = { rootDir: path.join(__dirname, 'config'), setupFiles: ['<rootDir>/setup.js'] };"
            },
            "config/setup.js",
        ),
        ("jest", {"test/api.test.js": "read(__dirname + '/../fixtures/pets.json');"}, "fixtures/pets.json"),
        ("jest", {"test/deep/x.js": "read(process.cwd() + '/fixtures/pets.json');"}, "fixtures/pets.json"),
        ("jest", {"test/deep/x.js": "read(`${__dirname}/../../data/pets.json`);"}, "data/pets.json"),
        (
            "jest",
            {"test/api.test.js": "const DIR = path.join(__dirname, '../fixtures');\nread(`${DIR}/pets.json`);"},
            "fixtures/pets.json",
        ),
        ("jest", {"test/api.test.js": "const SPEC = 'openapi.yaml';\nread(SPEC);"}, "openapi.yaml"),
        (
            "jest",
            {
                JEST: 'module.exports = { projects: ["<rootDir>/packages/*/jest.api.js"] };',
                "packages/api/jest.api.js": 'module.exports = { setupFiles: ["<rootDir>/setup.js"] };',
            },
            "packages/api/setup.js",
        ),
        (
            "jest",
            {
                "jest.config.js": 'module.exports = { rootDir: ".", ...require("./conf/base") };',
                "conf/base.js": 'module.exports = { setupFiles: ["<rootDir>/tools/setup.js"] };',
                "conf/tools/setup.js": "",
            },
            "tools/setup.js",
        ),
        ("mocha", {".mocharc.json": '{"node-option": ["import=./tools/setup.mjs"]}'}, "tools/setup.mjs"),
        (
            "vitest",
            {
                VITEST: 'import path, { join } from "node:path";\n'
                'export default { test: { setupFiles: path.join(import.meta.dirname, "tools", "setup.ts") } };'
            },
            "tools/setup.ts",
        ),
        (
            "vitest",
            {
                "test/api.test.js": "const load: NodeRequire = createRequire(import.meta.url);\n"
                'load("../support/fake.cjs");'
            },
            "support/fake.cjs",
        ),
        ("jest", {}, ".env"),
        ("mocha", {}, ".env.local"),
        ("jest", {JEST: 'module.exports = { roots: ["<rootDir>/src"] };'}, "src/__mocks__/cookie.js"),
    ],
)
def test_a_change_of_a_file_that_the_tests_load_counts(runner: str, files: dict[str, str], name: str) -> None:
    """Requirement: no daily run stays green while a file that the settings, a mock or a loader names has changed."""
    project = Project(runner, {**files, name: "old"})
    project.plan()
    assert project.edited() == ""
    project.write({"server.js": "new", "src/pets.js": "new"})
    assert project.edited() == ""
    project.write({name: "new"})
    assert project.edited() == name


@pytest.mark.parametrize(("runner", "call"), [("jest", "jest.mock"), ("vitest", "vi.mock")])
@pytest.mark.parametrize(
    ("module", "mock"),
    [
        ("../src/client", "src/__mocks__/client.js"),
        ("cookie", "__mocks__/cookie.js"),
        ("cookie", "src/__mocks__/cookie.js"),
        ("@shop/cookie", "__mocks__/@shop/cookie.ts"),
    ],
)
def test_a_mock_counts_even_if_it_looks_like_a_test(runner: str, call: str, module: str, mock: str) -> None:
    """Requirement: a method with the name of a test function does not hide a mock."""
    test = {"test/api.test.js": f'{call}("{module}");', "src/client.js": ""}
    project = Project(runner, {**test, mock: "exports.client = {\n  context() {}\n};"})
    project.plan()
    assert project.edited() == ""
    project.write({mock: "exports.client = {\n  context() { return 2; }\n};"})
    assert project.edited() == mock


@pytest.mark.parametrize("runner", ["jest", "vitest", "mocha"])
def test_a_test_file_in_a_mock_folder_is_no_helper(runner: str) -> None:
    """Requirement: an edit of a test file that runs brings back its own tests and not the whole suite."""
    project = Project(runner, {})
    project.test = "src/__mocks__/client.test.js"
    project.write({project.test: "test('old', () => {});"})
    project.plan()
    project.write({project.test: "test('new', () => {});"})
    assert project.edited() == ""


def test_the_recording_names_an_import_that_keeps_a_test_in(capfd: pytest.CaptureFixture[str]) -> None:
    """Requirement: a reader learns which import turns the plan off."""
    Project("jest", {"test/api.test.js": 'require("#fix/values");'}).plan()
    assert "test/api.test.js, since lesstests cannot follow this in it: #fix/values" in capfd.readouterr().err


@pytest.mark.parametrize(
    ("runner", "file", "text", "base", "inside"),
    [
        (
            "jest",
            ".babelrc",
            '{"extends": "./tools/base.json"}',
            "tools/base.json",
            '"plugins": ["../config/setup.js"]',
        ),
        (
            "mocha",
            ".mocharc.json",
            '{"extends": "./tools/base.json"}',
            "tools/base.json",
            '"file": "./config/setup.js"',
        ),
        (
            "mocha",
            ".mocharc.json",
            '{"extends": "./tools/base.json"}',
            "tools/base.json",
            '"node-option": ["import=./config/setup.js"]',
        ),
        (
            "jest",
            "package.json",
            '{"jest": {"preset": "./tools"}}',
            "tools/jest-preset.json",
            '"testEnvironment": "<rootDir>/config/setup.js"',
        ),
        (
            "jest",
            "package.json",
            '{"jest": {"preset": "./tools"}}',
            "tools/jest-preset.json",
            '"transform": {"x$": "<rootDir>/config/setup.js"}',
        ),
    ],
)
def test_a_base_in_json_with_a_single_setting_is_read(
    runner: str, file: str, text: str, base: str, inside: str
) -> None:
    """Requirement: a JSON base counts as settings with any key that can name a file."""
    project = Project(runner, {file: text, base: f"{{{inside}}}", "config/setup.js": "old"})
    project.plan()
    assert project.edited() == ""
    project.write({"config/setup.js": "new"})
    assert project.edited() == "config/setup.js"


def test_a_mere_word_or_a_start_file_is_no_data() -> None:
    """Requirement: test data such as the word package.json does not tie the plan to the file with that name."""
    text = 'const app = "../bin/www";\nawait write(join(folder, "package.json"));\nread(x, "names.txt", "README.md");'
    project = Project("jest", {"test/api.test.js": text, "bin/www": "", "README.md": "", "names.txt": "old"})
    assert not {"package.json", "README.md", "bin/www"} & project.plan().keys()
    project.write({"names.txt": "new"})
    assert project.edited() == "names.txt"


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 0)() == 0, reason="root can read every folder")
@pytest.mark.parametrize("name", ["data/postgres", "test/postgres", "test/secret.json"])
def test_what_nobody_can_read_stops_no_recording(name: str) -> None:
    """Requirement: a database folder of another user stops neither the recording nor the check."""
    file = name if name.endswith(".json") else f"{name}/base.json"
    project = Project("jest", {file: "{}"})
    mode = Path(name).stat().st_mode
    Path(name).chmod(0)
    try:
        project.plan()
        assert project.edited() == ""
    finally:
        Path(name).chmod(mode)


def test_a_name_that_many_files_share_keeps_the_test_in() -> None:
    """Requirement: if nobody can say which file a test means, that test always runs."""
    files = {f"data/{number}/pets.json": "" for number in range(6)}
    project = Project("jest", {"test/api.test.js": "read(`${DIR}/pets.json`);", "test/load.js": "", **files})
    project.plan()
    assert not [name for name in project.opened if name.startswith("data/")]
    project.write({"test/load.js": "read(`${DIR}/pets.json`);"})
    project.plan()
    assert project.edited() == "test/load.js: pets.json"


@pytest.mark.parametrize(
    ("settings", "text"),
    [
        (
            'globalSetup: "./jest/start.js"',
            "module.exports = async () => { await fetch(`${process.env.URL}/health`); };",
        ),
        (
            "globalSetup: './jest/start.js'",
            "const path = require('path');\nexport default () => path.join(process.env.TMP);",
        ),
        ('testEnvironment: "./jest/start.js"', "class Env { url = `${process.env.HOST}/api`; }\nmodule.exports = Env;"),
        ('setupFiles: ["./jest/start.js"]', "const server = setup(`${process.env.API}/pets`);\nexport default server;"),
        ('transform: { "x$": "./jest/start.js" }', "module.exports = { process: x => './data/' + x };"),
        ('transform: { ts: ["ts-jest", { tsconfig: "<rootDir>/tsconfig.spec.json" }] }', ""),
    ],
)
def test_a_setup_file_is_no_settings_file(tmp_path: Path, settings: str, text: str) -> None:
    """Requirement: an address that a setup file puts together does not make every run a full run."""
    (tmp_path / "shop").mkdir()
    (tmp_path / "tsconfig.base.json").write_text("{}")
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(tmp_path / "shop")
        files = {"jest/start.js": text, "tsconfig.spec.json": '{"extends": "../tsconfig.base.json"}'}
        project = Project("jest", {JEST: f"module.exports = {{ {settings} }};", **files})
        project.plan()
        assert project.edited() == ""


def test_a_new_file_that_replaces_a_folder_counts() -> None:
    """Requirement: Node takes lib.js before lib/index.js, so a new lib.js brings every test back."""
    project = Project("jest", {"test/api.test.js": 'require("./lib");', "test/lib/index.js": "old"})
    project.plan()
    assert project.edited() == ""
    project.write({"test/lib.js": "new"})
    assert project.edited() == "test/lib.js"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (JEST, 'module.exports = { preset: "../../jest.preset.js" };'),
        (JEST, "const path = require('path');\nmodule.exports = { x: path.join(__dirname, '../../jest.preset.js') };"),
        (JEST, "module.exports = { setupFiles: [`${__dirname}/../../jest.preset.js`] };"),
        (JEST, 'module.exports = { preset: "@shop/config" };'),
        ("package.json", '{"jest": {"setupFiles": ["<rootDir>/../../jest.preset.js"]}}'),
    ],
)
def test_a_file_outside_the_project_that_the_settings_name_counts(tmp_path: Path, name: str, text: str) -> None:
    """Requirement: a plan of one package of a repository does not miss the settings that it shares."""
    inside = tmp_path / "packages/api"
    shared = {"jest.preset.js": "", "packages/config/package.json": "{}", "packages/config/jest-preset.js": ""}
    Project.write({**shared, "coverage/api/x.json": ""})
    (tmp_path / "node_modules/@shop").mkdir(parents=True)
    (tmp_path / "node_modules/@shop/config").symlink_to("../../packages/config")
    inside.mkdir(parents=True)
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(inside)
        project = Project("jest", {JEST: 'module.exports = { coverageDirectory: "../../coverage/api" };'})
        project.plan()
        assert project.edited() == ""
        project.write({name: text})
        project.plan()
        assert project.edited() == ""
        project.write({file: "// changed" for file in ("../../jest.preset.js", "../config/jest-preset.js")})
        assert project.edited() == ("../config/jest-preset.js" if "@shop" in text else "../../jest.preset.js")


@pytest.mark.parametrize("text", ['require("@shop/config")', '{ preset: "@shop/config" }'])
def test_a_shared_config_package_is_no_application(text: str) -> None:
    """Requirement: an index.js that only the settings load counts, with the files that it names."""
    folder = "packages/config/"
    files = {f"{folder}package.json": "{}", f"{folder}setup.js": "old", f"{folder}jest-preset.js": "old"}
    files[f"{folder}index.js"] = 'module.exports = { setupFiles: [require.resolve("./setup.js")] };'
    project = Project("jest", {JEST: f"module.exports = {text};", **files})
    Path("node_modules/@shop").mkdir(parents=True)
    Path("node_modules/@shop/config").symlink_to("../../packages/config")
    assert {f"{folder}index.js", f"{folder}setup.js"} <= project.plan().keys()
    assert project.edited() == ""
    project.write({f"{folder}jest-preset.js": "new"})
    assert project.edited() == f"{folder}jest-preset.js"


@pytest.mark.parametrize("place", ["support", "../outside"])
def test_a_linked_folder_counts_like_a_folder_of_the_tests(tmp_path: Path, place: str) -> None:
    """Requirement: data below a link in a test folder counts, and a link that goes round ends."""
    inside = tmp_path / "project"
    inside.mkdir()
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(inside)
        project = Project("jest", {f"{place}/pets.json": "[1]", "test/more/x.json": "1"})
        Path("test/shared").symlink_to(Path("..", place), target_is_directory=True)
        Path("test/more/round").symlink_to("..", target_is_directory=True)
        Path("test/up").symlink_to("..", target_is_directory=True)
        project.plan()

        # Nobody can hash a file outside the project, so every test runs.
        assert project.edited() == ("" if place == "support" else "test/shared/pets.json: outside")
        project.write({f"{place}/pets.json": "[2]"})
        assert project.edited().startswith("test/shared/pets.json")
        project.write({f"{place}/pets.json": "[1]", f"{place}/new.json": "1"})
        assert project.edited()


@pytest.mark.parametrize(
    "text",
    [
        "const path = require('path');\nmodule.exports = { setupFiles: [path.join(process.env.HOME, 'setup.js')] };",
        "module.exports = { setupFiles: [`./config/${process.env.KIND}.js`] };",
        "const folder = 'config';\nmodule.exports = { setupFiles: ['./' + folder + '/setup.js'] };",
    ],
)
def test_settings_that_nobody_can_follow_bring_back_every_test(text: str) -> None:
    """Requirement: if the settings compute a path, every test runs and the output names the file."""
    project = Project("jest", {JEST: text})
    project.plan()
    assert project.edited() == f"{JEST}: a computed path"


def test_ordinary_settings_keep_the_plan() -> None:
    """Requirement: common settings that name no unclear path do not turn the plan off."""
    text = """import path from "node:path";
import { defineConfig } from "vitest/config";
const names = new Set(["a", "b"]);
const here = typeof __dirname !== "undefined" ? __dirname : path.dirname(fileURLToPath(import.meta.url));
export default defineConfig({
  resolve: { alias: { "@": path.resolve(__dirname, "./src"), src: `${process.cwd()}/src`, lib: path.join(here, "x") } },
  server: { proxy: { "/api": { rewrite: p => `/v1${p}` } } },
  build: { external: id => [...names].some(name => id.startsWith(`${name}/`)), banner: ["a", "b"].join("/") },
  test: { include: ["test/**/*.test.js"], coverage: { reportsDirectory: "./coverage" },
    outputFile: `./reports/${process.env.NAME}`,
    cacheDir: path.join(os.tmpdir(), "shop"), env: { URL: `http://localhost:${process.env.PORT}/api` } },
  plugins: [{ resolveId(id) { return Promise.resolve(id); } }],
});
"""
    files = {"node_modules/vitest/index.js": "", ".env": "OUT=../"}
    project = Project("vitest", {VITEST: text, **files})
    assert not [name for name in project.plan() if ": " in name]
    assert project.edited() == ""


def test_a_plan_of_an_older_lesstests_leaves_out_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: a plan that can miss changed files asks for a new one."""
    project = Project("jest", {})
    project.plan()
    plan = json.loads(Path("daily.json").read_text())
    del plan["opened"][OpenedFiles.rule]
    Path("daily.json").write_text(DailyPlan.encode(plan))
    project.opened = plan["opened"]
    assert project.edited() == OpenedFiles.rule
    with pytest.raises(SystemExit) as stop:
        main(["daily", "--check", "daily.json"])
    assert stop.value.code == 1
    output = capsys.readouterr().out
    assert "this plan comes from an older lesstests" in output
    assert "Record again with LESSTESTS_SOURCES=1 and make a new plan." in output


@pytest.mark.parametrize("test", ["test_api.py::test_{}", "com.shop.Api#{}", "playwright#a.js/{}"])
def test_only_a_javascript_plan_can_be_older(test: str) -> None:
    """Requirement: a plan of another runner never asks for a new plan because of the JavaScript rule."""
    kept, copy = test.format("kept"), test.format("copy")
    plan = {"version": 1, "recorded": 1, "sources": {kept: "a" * 64, copy: "a" * 64}, "dropped": {copy: [kept]}}
    Path("daily.json").write_text(DailyPlan.encode(plan))
    assert OpenedFiles.rule not in DailyPlan(Path("daily.json")).edited(Path.cwd())


def test_settings_with_many_brackets_stay_fast() -> None:
    """Requirement: no text of 200 kB makes the search for paths slow."""
    paths = {
        f"/pets/{number}/owner": {"get": {"summary": "../x", "file": {"type": "string"}}} for number in range(8_000)
    }
    project = Project("jest", {JEST: "module.exports = { globals: { spec: './openapi.json' } };"})
    project.write({"openapi.json": json.dumps({"paths": paths})})
    started = time.perf_counter()
    assert "openapi.json" in project.plan()
    assert time.perf_counter() - started < 3
    head = "const path = require('path');\n"
    for text in (
        "path.join(" * 20_000,
        "(a(b(c)" * 30_000,
        "path.join(__dirname, f(g(h(1))), 'a')," * 5_000,
        "a" * 200_000,
    ):
        project = Project("jest", {JEST: head + text})
        started = time.perf_counter()
        project.plan()
        assert time.perf_counter() - started < 10
