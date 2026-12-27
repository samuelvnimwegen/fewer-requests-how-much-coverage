"""Check that a daily plan holds the files outside the project and in linked packages that only the tests use."""

import json
import shutil
from pathlib import Path

import pytest

from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles
from tests.suite.test_daily_js_settings import JEST, VITEST, Project

APP = 'require("@shop/db"); require("../../../common/both"); module.exports = {};'
REPOSITORY = {
    "jest.preset.js": 'module.exports = { setupFiles: [require.resolve("./tools/setup.js")] };',
    "tools/setup.js": 'require("./deep");',
    "tools/deep.js": "",
    "tools/other.js": "",
    "common/make.js": 'const pets = require("fs").readFileSync(require("path").join(__dirname, "pets.sql"));',
    "common/pets.sql": "1",
    "common/both.js": "",
    "packages/config/package.json": '{"main": "base.js"}',
    "packages/config/base.js": 'module.exports = { setupFiles: ["@shop/config/setup.js"] };',
    "packages/config/setup.js": "",
    "packages/kit/package.json": '{"main": "dist/index.js"}',
    "packages/kit/src/index.ts": 'import "@shop/deep"; import "@shop/db";',
    "packages/kit/src/rows.json": "[]",
    "packages/kit/src/index.test.ts": "",
    "packages/kit/README.md": "",
    "packages/deep/package.json": "{}",
    "packages/deep/index.js": 'require("../../common/base")',
    "common/base.js": "",
    "packages/db/package.json": "{}",
    "packages/db/index.js": 'require("@shop/log")',
    "packages/log/package.json": "{}",
    "packages/log/index.js": "",
    "packages/web/package.json": '{"scripts": {"start": "node index.js"}}',
    "packages/web/index.js": "",
    "coverage/api.json": "",
    "dist/report.json": "",
    ".env": "",
}
SETTINGS = """module.exports = { ...require("@shop/config"), preset: "../../jest.preset.js",
  results: "../../dist/report.json", folder: require("path").join(__dirname, "../../coverage/api.json"),
  env: require("dotenv").config({ path: "../../.env" }) };"""
TEST = 'require("../src/pets"); require("../../../common/make"); require("@shop/kit"); require("@shop/web");'


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if not shutil.which("node"):
        pytest.skip("Node is not installed")
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def project(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    """Make one package of a repository and record its tests.

    Returns:
        The project, with a plan.
    """
    Project.write(REPOSITORY)
    links = folder / "node_modules/@shop"
    links.mkdir(parents=True)
    for package in (folder / "packages").iterdir():
        (links / package.name).symlink_to(package)
    (folder / "packages/api").mkdir()
    monkeypatch.chdir(folder / "packages/api")
    Project.write({"node_modules/dotenv/index.js": ""})
    project = Project("jest", {JEST: SETTINGS, "test/api.test.js": TEST, "src/pets.js": APP})
    project.plan()
    return project


@pytest.mark.parametrize(
    "name",
    [
        "../../jest.preset.js",
        "../../tools/setup.js",
        "../../tools/deep.js",
        "../../common/make.js",
        "../../common/pets.sql",
        "../config/base.js",
        "../config/setup.js",
        "../kit/src/index.ts",
        "../kit/src/rows.json",
        "../kit/package.json",
        "../deep/index.js",
        "../../common/base.js",
        "../../.env",
    ],
)
def test_a_file_outside_the_project_that_only_the_tests_use_counts(project: Project, name: str) -> None:
    """Requirement: an edit or a removal brings back every test, and an unchanged file does not."""
    assert project.edited() == ""
    text = Path(name).read_text()
    project.write({name: text + " "})
    assert project.edited() == name
    project.write({name: text})
    assert project.edited() == ""
    Path(name).unlink()
    assert project.edited() == name


def test_a_shared_file_of_the_application_or_of_nobody_keeps_the_plan(project: Project) -> None:
    """Requirement: the tests must judge the application, also the part that lies in another package."""
    for name in (
        "common/both.js",
        "tools/other.js",
        "coverage/api.json",
        "dist/report.json",
        "packages/db/index.js",
        "packages/log/index.js",
        "packages/web/index.js",
        "packages/kit/src/index.test.ts",
        "packages/kit/README.md",
    ):
        project.write({f"../../{name}": "changed"})
    assert project.edited() == ""


def test_a_package_inside_the_project_counts() -> None:
    """Requirement: a link to a folder of the project itself is no installed package."""
    files = {"packages/kit/package.json": "{}", "packages/kit/index.js": "", "packages/shop/package.json": "{}"}
    files |= {"packages/shop/app.js": "", "test/api.test.js": 'require("@shop/kit"); require("@shop/shop/app")'}
    project = Project("vitest", files)
    Path("node_modules/@shop").mkdir(parents=True)
    for name in ("kit", "shop"):
        Path("node_modules/@shop", name).symlink_to(Path("packages", name).resolve())
    project.plan()
    project.write({"packages/shop/app.js": "changed"})
    assert project.edited() == ""
    project.write({"packages/kit/index.js": "changed"})
    assert project.edited() == "packages/kit/index.js"


@pytest.mark.parametrize(
    ("runner", "files"),
    [
        ("vitest", {VITEST: 'export default { test: { projects: ["../web"] } };'}),
        ("jest", {"test/api.test.js": 'require("./help")', "test/help.js": 'require("../../common/lost")'}),
        ("jest", {"test/help.js": 'require("../../common/computed")'}),
    ],
)
def test_what_nobody_can_follow_outside_still_brings_back_every_test(
    folder: Path, monkeypatch: pytest.MonkeyPatch, runner: str, files: dict[str, str]
) -> None:
    """Requirement: a folder, a file that does not say what it reads and a computed import give a full run."""
    Project.write({"web/index.js": "", "common/lost.js": 'load("rows.sql")', "common/computed.js": "require(name)"})
    (folder / "api").mkdir()
    monkeypatch.chdir(folder / "api")
    project = Project(runner, files)
    project.plan()
    assert ": " in project.edited()


def test_a_plan_without_the_outside_files_is_an_older_plan(project: Project) -> None:
    """Requirement: a plan that holds no linked package runs every test."""
    plan = json.loads(Path("daily.json").read_text())
    plan["opened"]["lesstests rule 2"] = plan["opened"].pop(OpenedFiles.rule)
    project.opened = plan["opened"]
    Path("daily.json").write_text(DailyPlan.encode(plan))
    assert project.edited() == OpenedFiles.rule


@pytest.mark.parametrize("name", ["../../tools/setup.js", "../kit/src/index.ts"])
@pytest.mark.parametrize("copied", [False, True])
def test_an_outside_file_that_changes_during_the_recording_brings_back_every_test(
    project: Project, name: str, copied: bool
) -> None:
    """Requirement: the tests ran with another text than the plan reads, also if a copy keeps its old date."""
    date = f"fs.utimesSync('{name}', 1, 1)" if copied else ""
    project.plan(during=f"const fs = require('fs'); fs.writeFileSync('{name}', '// new'); {date}")
    assert project.edited() == f"{name}: changed during the recording"


@pytest.mark.parametrize("reader", ["../../tools/setup.js", "test/api.test.js"])
def test_an_outside_file_is_not_taken_for_one_of_the_project_with_the_same_name(project: Project, reader: str) -> None:
    """Requirement: a path from several parts leads to the file that it names."""
    up = '"data"' if "tools" in reader else '"..", "..", "..", "tools", "data"'
    text = f'const path = require("path"); load(path.join(__dirname, {up}, "pets.json"));'
    project.write({"../../tools/data/pets.json": "[1]", "data/pets.json": "[1]", reader: text})
    project.plan()
    assert project.edited() == ""
    project.write({"../../tools/data/pets.json": "[2]"})
    assert project.edited() == "../../tools/data/pets.json"


@pytest.mark.parametrize(
    ("package", "files", "counts"),
    [
        ("shop", {"package.json": '{"scripts": {"start:prod": "node dist"}}'}, False),
        ("shop", {"package.json": '{"scripts": {"serve": "node dist"}}'}, False),
        ("shop", {"src/http/server.ts": "app.listen(80)"}, False),
        ("shop", {"src/index.ts": "make().listen (port)"}, False),
        ("shop", {"package.json": '{"scripts": {"restart": "node dist"}}'}, True),
        ("shop", {"src/mock.ts": "server.listen()"}, True),
        ("shop", {"src/mock.ts": 'server.listen({ onUnhandledRequest: "error" })'}, True),
        ("shop", {"src/mock.ts": "app.listen(0)"}, True),
        ("test-utils", {"src/server.ts": "mock.listen(0)"}, True),
    ],
)
def test_a_linked_application_stays_out_and_is_named(
    project: Project, package: str, files: dict[str, str], counts: bool, capfd: pytest.CaptureFixture[str]
) -> None:
    """Requirement: the tests must judge an application in another package, and the user can see which ones it holds."""
    place = f"../{package}/"
    files = {"package.json": "{}", "src/code.ts": "", **files}
    project.write({place + name: text for name, text in files.items()})
    Path("../../node_modules/@shop", package).symlink_to(Path(place).resolve())
    project.write({"test/api.test.js": f'require("@shop/{package}"); require("@shop/web"); require("@shop/db");'})
    capfd.readouterr()
    project.plan()
    names = "../web" if counts else f"../{package}, ../web"
    line = f"The daily plan does not see changes of these linked packages, since they look like applications: {names}\n"
    output = capfd.readouterr().err
    project.write({place + "src/code.ts": "changed"})
    assert project.edited() == (place + "src/code.ts" if counts else "")
    assert output == line
