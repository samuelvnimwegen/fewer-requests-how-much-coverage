import ast
import contextlib
import warnings
from pathlib import Path

import pytest

from lesstests.suite.plugin.lesstests_marks import HelperImports, PytestSources

SHOP = {
    "shop/settings.py": "ROOT_URLCONF = 'shop.urls'",
    "shop/urls.py": "from shop.pets import views",
    "shop/pets/__init__.py": "",
    "shop/pets/views.py": "from .models import Pet",
    "shop/pets/models.py": "Pet = 1",
}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _hash(root: Path, test: str) -> str | None:
    return PytestSources(root, {root / test}).digest(root / test)


@pytest.mark.parametrize(
    ("test", "files", "helper"),
    [
        ("from helpers import call", {"e2e/helpers.py": "call = 1"}, "e2e/helpers.py"),
        ("from support import client", {"support/client.py": ""}, "support/client.py"),
        ("import one", {"e2e/one.py": "from support.two import x", "support/two.py": "x = 1"}, "support/two.py"),
        ("import one", {"e2e/one.py": "import two", "e2e/two.py": "import one"}, "e2e/two.py"),
        ("from kit import x", {"kit/__init__.py": "from .a import x", "kit/a.py": "x = 1"}, "kit/a.py"),
        ("from kit import *", {"kit/__init__.py": "__all__ = ['a']", "kit/a.py": ""}, "kit/a.py"),
        ("import sys\nsys.path.append('lib')\nimport client", {"lib/client.py": ""}, "lib/client.py"),
        ("from test_base import login", {"e2e/test_base.py": "login = 1"}, "e2e/test_base.py"),
        (
            "",
            {"conftest.py": "pytest_plugins = ['support.fixtures']", "support/fixtures.py": ""},
            "support/fixtures.py",
        ),
        ("import client", {"e2e/client.py": "", "shop/net.py": "import client"}, "e2e/client.py"),
        ("from importlib import import_module\nimport_module('helpers')", {"e2e/helpers.py": ""}, "e2e/helpers.py"),
    ],
)
def test_a_helper_outside_a_test_folder_counts(tmp_path: Path, test: str, files: dict[str, str], helper: str) -> None:
    """Requirement: A changed helper brings its test back, wherever the helper is and however it is imported."""
    _write(tmp_path, SHOP | files | {"e2e/test_api.py": test})
    before = _hash(tmp_path, "e2e/test_api.py")
    assert before is not None
    _write(tmp_path, {helper: "changed = True"})
    assert _hash(tmp_path, "e2e/test_api.py") != before


@pytest.mark.parametrize("changed", ["shop/pets/views.py", "shop/pets/models.py", "shop/urls.py"])
def test_application_code_stays_out(tmp_path: Path, changed: str) -> None:
    """Requirement: A file the application uses itself does not bring tests back, also when a test imports it."""
    test = "from shop.pets.models import Pet\nfrom shop.pets.views import *\nimport shop.urls\n"
    _write(tmp_path, SHOP | {"shop/pets/test_api.py": test})
    before = _hash(tmp_path, "shop/pets/test_api.py")
    _write(tmp_path, {changed: SHOP[changed] + "\nchanged = True"})
    assert _hash(tmp_path, "shop/pets/test_api.py") == before


def test_application_code_on_another_import_path_stays_out(tmp_path: Path) -> None:
    files = {"config/urls.py": "from pets.api import router", "apps/pets/api.py": "", "apps/pets/kit.py": ""}
    _write(tmp_path, files | {"apps/pets/tests.py": "from pets.api import router\nfrom pets.kit import x"})
    before = _hash(tmp_path, "apps/pets/tests.py")
    _write(tmp_path, {"apps/pets/api.py": "changed = True"})
    assert _hash(tmp_path, "apps/pets/tests.py") == before
    _write(tmp_path, {"apps/pets/kit.py": "changed = True"})
    assert _hash(tmp_path, "apps/pets/tests.py") != before


@pytest.mark.parametrize(
    "test",
    [
        "import importlib\nname = 'helpers'\nimportlib.import_module(name)",
        "from importlib import import_module as load\nload('helpers')",
        "import runpy\nrunpy.run_path('e2e/helpers.py')",
        "exec(open('e2e/helpers.py').read())",
        "import broken",
    ],
)
def test_a_test_with_an_unclear_import_always_runs(tmp_path: Path, test: str) -> None:
    """Requirement: Without a sure list of imports the test gets no hash, so no plan can leave it out."""
    _write(tmp_path, {"e2e/test_api.py": test, "e2e/helpers.py": "", "e2e/broken.py": "def (:"})
    assert _hash(tmp_path, "e2e/test_api.py") is None


def test_warnings_of_the_project_do_not_change_the_hash(tmp_path: Path) -> None:
    """Requirement: `filterwarnings = error` in pytest gives the same hash as the offline check."""
    _write(tmp_path, {"e2e/test_api.py": "import helpers", "e2e/helpers.py": "x = '\\d'"})
    with warnings.catch_warnings(action="error"):
        strict = _hash(tmp_path, "e2e/test_api.py")
    assert strict is not None and strict == _hash(tmp_path, "e2e/test_api.py")


def test_a_shared_helper_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    names = [f"tests/test_{i}.py" for i in range(5)]
    _write(tmp_path, dict.fromkeys(names, "import test_common") | {"tests/test_common.py": "x = 1"})
    tests = {tmp_path / name for name in names}
    alone = [PytestSources(tmp_path, tests).digest(test) for test in sorted(tests)]
    opened, real = list[Path](), Path.open
    monkeypatch.setattr(Path, "open", lambda path, *args, **kwargs: opened.append(path) or real(path, *args, **kwargs))

    PytestSources(tmp_path, tests).digest(min(tests))
    once = opened.count(tmp_path / "tests/test_common.py")
    opened.clear()
    sources = PytestSources(tmp_path, tests)

    assert [sources.digest(test) for test in sorted(tests)] == alone
    assert opened.count(tmp_path / "tests/test_common.py") == once > 0


@pytest.mark.parametrize(
    ("files", "helper"),
    [
        ({"tests/test_api.py": "from support.client import call"}, "support/client.py"),
        ({"tests/test_api.py": "import base", "tests/base.py": "from support import client"}, "support/client.py"),
        ({"tests/test_api.py": "", "conftest.py": "from support.client import *"}, "support/client.py"),
        ({"tests/test_api.py": "", "tests/conftest.py": "pytest_plugins = 'support.client'"}, "support/client.py"),
        ({"tests/test_api.py": "from shop.testing import Case", "shop/testing.py": ""}, "shop/testing.py"),
        ({"tests/test_api.py": "from pets.tests.base import x", "pets/tests/base.py": ""}, "pets/tests/base.py"),
        ({"tests/test_api.py": "from support.client import x\nimport_module(name)"}, "support/client.py"),
    ],
)
def test_a_helper_elsewhere_counts_for_a_test_folder(tmp_path: Path, files: dict[str, str], helper: str) -> None:
    """Requirement: a test in a test folder comes back when a helper outside that folder changes."""
    _write(tmp_path, SHOP | {"support/client.py": ""} | files)
    before = _hash(tmp_path, "tests/test_api.py")
    assert before is not None
    _write(tmp_path, {helper: "changed = True"})
    assert _hash(tmp_path, "tests/test_api.py") != before


def test_a_test_folder_without_such_a_helper_keeps_its_plan(tmp_path: Path) -> None:
    """Requirement: application code brings no test back, and a hash from before this rule still holds."""
    test = "from shop.pets.models import Pet\nimport shop.urls, base\n"
    files = {"tests/test_api.py": test, "tests/base.py": "", "support/client.py": ""}
    _write(tmp_path, SHOP | files)
    before = _hash(tmp_path, "tests/test_api.py")
    assert before == "85ce71b59bf81b7022c67f8506f7dc5c44456bbd75c62b2a00a844a5053e9b24"
    _write(tmp_path, {name: text + "\nchanged = True" for name, text in (*SHOP.items(), ("support/client.py", ""))})
    assert _hash(tmp_path, "tests/test_api.py") == before


APPLICATIONS = [
    ({"app.py": "from flask import Flask\napp = Flask(__name__)"}, "app.py"),
    ({"app.py": "import fastapi, store\napp = fastapi.FastAPI()", "store.py": ""}, "store.py"),
    ({"app.py": "from flask import Flask\nclass ShopFlask(Flask):\n    pass\napp = ShopFlask('shop')"}, "app.py"),
    ({"app.py": "from apiflask import APIFlask\napp = APIFlask(__name__)"}, "app.py"),
    ({"app.py": "from aiohttp import web\napp = web.Application()"}, "app.py"),
    ({"app.py": "import falcon.asgi\napp = falcon.asgi.App()"}, "app.py"),
    ({"app.py": "import starlette.applications as s\napp = s.Starlette()"}, "app.py"),
    ({"app.py": "def create():\n    from litestar import Litestar\n    return Litestar([])"}, "app.py"),
    ({"app.py": "from api.web import make\napp = make()", "Procfile": "web: gunicorn app:app"}, "app.py"),
    ({"app.py": "", "Dockerfile": 'CMD ["python", "app.py"]'}, "app.py"),
    ({"app.py": "", "Dockerfile": "ENTRYPOINT gunicorn \\\n  # The port\n  -b :80 app:api"}, "app.py"),
    ({"app.py": "", "Dockerfile": 'entrypoint ["python"]\ncmd ["app.py"]'}, "app.py"),
    ({"app.py": "", "compose.yml": "services:\n  api:\n    command: uvicorn app:api"}, "app.py"),
    ({"app.py": "", "compose.yml": "services:\n  api:\n    command:\n    - python\n    - app.py"}, "app.py"),
    ({"app.py": "", "compose.yml": "services:\n  api:\n    entrypoint: >\n      python\n\n      app.py"}, "app.py"),
    ({"app.py": "", "pyproject.toml": "[project.scripts]\nserve = 'app:main'"}, "app.py"),
    ({"app.py": "", "pyproject.toml": "[tool.poetry.scripts]\n\nserve = 'app:main'\n\n[tool.ruff]\n"}, "app.py"),
]
HELPERS = [
    ("tests/server.py", "import flask\napp = flask.Flask('pay')", {}),
    ("shop/tests/server.py", "import flask\napp = flask.Flask('pay')", {}),
    ("e2e/server.py", "import flask\napp = flask.Flask('pay')", {"e2e/test_pets.py": ""}),
    ("e2e/pay/server.py", "import flask\napp = flask.Flask('pay')", {"e2e/conftest.py": ""}),
    ("fake_pay.py", "import flask\napp = flask.Flask('pay')", {}),
    ("mocks/pay.py", "import flask\napp = flask.Flask('pay')", {}),
    ("shop/testing.py", "import fastapi\napp = fastapi.FastAPI()", {}),
    ("client.py", "text = 'app = Flask(__name__)'", {}),
    ("client.py", "from flask import Flask\ndef call(app: Flask):\n    pass", {}),
    ("client.py", "app = Flask(__name__)\nprint 'Python 2'", {}),
    ("drinks.py", "class Bottle:\n    pass\ncola = Bottle()", {}),
    ("client.py", "class ShopFlask:\n    pass\nshop = ShopFlask()", {}),
    ("client.py", "from flask import Flask\nclass Flask:\n    pass\nshop = Flask()", {}),
    ("client.py", "import flask\nclass Flask(flask.Flask):\n    pass\nshop = Flask()", {}),
    ("client.py", "from flask import Flask\ndef Flask():\n    pass\nshop = Flask()", {}),
    ("client.py", "from flask import Flask\ndef call(Flask):\n    return Flask()", {}),
    ("client.py", "from flask import Flask\nFlask = dict\nshop = Flask()", {}),
    ("client.py", "import flask\nclass MyFlask(flask.Flask):\n    pass\nclass MyFlask:\n    pass\nMyFlask()", {}),
    ("client.py", "from .flask import Flask\nshop = Flask()", {}),
    ("client.py", "from bottle import Bottle\ncola = Bottle()", {"bottle.py": ""}),
    ("client.py", "from bottle.app import Bottle\ncola = Bottle()", {"bottle/__init__.py": ""}),
    ("client.py", "from bottle.app import Bottle\ncola = Bottle()", {"bottle/app.py": ""}),
    ("client.py", "from drinks import Jar as Flask\nfrom flask import Flask\ncola = Flask()", {}),
    ("client.py", "import flask\nclass MyFlask:\n    pass\nclass MyFlask(flask.Flask):\n    pass\nMyFlask()", {}),
    ("client.py", "from flask import Blueprint\npages = Blueprint('Flask', __name__)", {}),
    ("client.py", "import flask, drinks\ncola = drinks.Bottle()", {}),
    ("client.py", "from drinks import Jar as Flask\ncola = Flask()", {}),
    ("kit/payments.py", "from flask import Flask\nclass Payments(Flask):\n    pass\npay = Payments('pay')", {}),
    (
        "payments.py",
        "from flask import Flask\nclass Base(Flask):\n    pass\nclass PayFlask(Base):\n    pass\npay = PayFlask()",
        {},
    ),
    ("payments.py", "from flask import Flask as Web\npay = Web('pay')", {}),
    ("payments.py", "from apiflask import APIFlask as Api\npay = Api('pay')", {}),
    ("payments.py", "from aiohttp.web import Application\npay = Application()", {}),
    ("payments.py", "from falcon import App\npay = App()", {}),
    ("payments.py", "from aiohttp.web import Application  # Not web.Application\npay = Application()", {}),
    ("client.py", "import drinks.bottle\ncola = drinks.bottle.Bottle()", {"drinks/bottle.py": ""}),
    ("client.py", "def call(self):\n    return self.bottle.Bottle()", {}),
    ("postgres.py", "", {"compose.yaml": "services:\n  db:\n    image: postgres:alpine"}),
    ("seed.py", "", {"compose.yaml": "services:\n  api:\n    command: serve\n    volumes: ['./seed.py:/seed.py']"}),
    ("seed.py", "", {"compose.yaml": "services:\n  api:\n    command: serve # not seed.py"}),
    ("python.py", "", {"Dockerfile": "FROM python:slim\nCMD serve"}),
    ("seed.py", "", {"Dockerfile": "# python seed.py fills the test database\nCMD serve"}),
    ("seed.py", "", {"Dockerfile": "COPY seed.py /\nRUN python seed.py\nCMD serve"}),
    ("seed.py", "", {"Dockerfile": "HEALTHCHECK CMD python seed.py\nCMD serve"}),
    ("seed.py", "", {"Dockerfile": "CMD npm run seed:data"}),
    (
        "seed.py",
        "",
        {"compose.yaml": "services:\n  api:\n    command: serve # python seed.py\n    user: seed:x"},
    ),
    ("seed.py", "", {"compose.yaml": "services:\n  a:\n    command: python -V\n  b:\n    command: run seed:data"}),
    ("web.py", "", {"Procfile": "web:gunicorn shop:api"}),
    ("pay.py", "", {"compose.test.yml": "services:\n  pay:\n    command: python pay.py"}),
    ("pay.py", "", {"pyproject.toml": "[project.entry-points.pytest11]\npay = 'pay:plugin'"}),
    ("pay.py", "", {"pyproject.toml": "[project.scripts"}),
    ("pay.py", "", {"pyproject.toml": "[project.scripts]\n\n[tool.pay]\nmock = 'pay:plugin'"}),
]


@pytest.mark.parametrize(("files", "changed"), APPLICATIONS)
@pytest.mark.parametrize(
    ("test", "folder"), [("tests/test_api.py", "tests"), ("tests/test_api.py", "."), ("e2e/test_api.py", "e2e")]
)
def test_an_application_that_only_tests_import_stays_out(
    tmp_path: Path, files: dict[str, str], changed: str, test: str, folder: str
) -> None:
    """Requirement: a change of the application a server starts by name brings no test back."""
    client = {f"{folder}/client.py": "", f"{folder}/conftest.py": "import client, app"}
    _write(tmp_path, files | client | {test: "import app, store"})
    before = _hash(tmp_path, test)
    assert before is not None
    _write(tmp_path, {changed: files[changed] + "\nchanged = True"})
    assert _hash(tmp_path, test) == before
    _write(tmp_path, {f"{folder}/client.py": "changed = True"})
    assert _hash(tmp_path, test) != before


@pytest.mark.parametrize(("helper", "text", "others"), HELPERS)
def test_a_helper_with_an_application_of_its_own_counts(
    tmp_path: Path, helper: str, text: str, others: dict[str, str]
) -> None:
    """Requirement: a stand in for another service is no application, so its change brings the test back."""
    module = helper.removesuffix(".py").replace("/", ".")
    _write(tmp_path, {helper: text, "tests/test_api.py": f"import {module}"} | others)
    before = _hash(tmp_path, "tests/test_api.py")
    assert before is not None
    _write(tmp_path, {helper: text + "\nchanged = 1"})
    assert _hash(tmp_path, "tests/test_api.py") != before


class NamesOnly(HelperImports):
    """The first rule, which looked only at the names of calls and at any name in a start file."""

    _calls = ("Flask", "FastAPI", "Starlette", "Litestar", "Sanic", "Quart", "Bottle")
    _calls += ("web.Application", "falcon.App", "falcon.asgi.App", "falcon.API")

    def _makes(self, path: Path) -> bool:
        with contextlib.suppress(SyntaxError):
            calls = [node.func for node in ast.walk(ast.parse(path.read_bytes())) if isinstance(node, ast.Call)]
            return any(ast.unparse(call).endswith(self._calls) for call in calls)
        return False

    def _started(self) -> set[Path]:
        files = [p for name in ("Procfile", "Dockerfile*", "*compose*.y*ml") for p in self.root.glob(name)]
        texts = [p.read_text() for p in files if "test" not in p.name]
        if (config := self.root / "pyproject.toml").is_file():
            texts += self._scripts.findall(config.read_text())
        names = {name.replace("/", ".") for text in texts for name in self._start.findall(text)}
        return set[Path]().union(*(self._find(self.root / "Procfile", (name,), 0, code=True) for name in names))


@pytest.mark.parametrize("files", [files for files, _ in APPLICATIONS] + [{h: t} | o for h, t, o in HELPERS])
def test_the_application_is_part_of_what_names_alone_find(tmp_path: Path, files: dict[str, str]) -> None:
    """Requirement: a helper that the first rule saw never goes unseen, so a stricter rule only runs more tests."""
    imports = [name.removesuffix(".py").replace("/", ".") for name in files if name.endswith(".py")]
    _write(tmp_path, files | {"tests/test_api.py": f"import {', '.join(imports)}"})
    tests = {tmp_path / "tests/test_api.py"}
    first, now = NamesOnly(tmp_path, tests, []), HelperImports(tmp_path, tests, [])
    outside = now.files - now.tests
    assert now._applications(outside) <= first._applications(outside)
    assert first.helpers <= now.helpers


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import a.b as c, d", [(["a.b"], 0), (["d"], 0)]),
        ("if x: import a; from b import c", [(["a"], 0), (["b", "b.c"], 0)]),
        ("from . import (  # Why\n    a,\n    b as c,\n)", [(["", ".a", ".b"], 1)]),
        ("from .. x import y, \\\n    z", [(["x", "x.y", "x.z"], 2)]),
        ("from a import *", [(["a", "a.*"], 0)]),
        ("'''\nimport a\n'''\nx = \"import b\"  # import c\nimport d", [(["d"], 0)]),
        ("x = f\"{y['import a']}\"\nx = r'\\''\nimport b", [(["b"], 0)]),
        ("def f():\n    yield from a\n    raise A from b\n    import c", [(["c"], 0)]),
        ("important = importlib = 1", []),
    ],
)
def test_the_scan_reads_what_the_parser_reads(source: str, expected: list[tuple[list[str], int]]) -> None:
    """Requirement: reading imports without the parser gives the same names."""
    assert HelperImports.statements(source.encode()) == (expected, False)


@pytest.mark.parametrize(
    "source",
    [
        'x = f"{y["a"]}"\nimport b',
        """x = f"{y["'''"]}"\nimport a\nz = f"{y["'''"]}"\nimport b""",
        """x = "f" + f"{y[{}["'''"]]}"\nimport a\nz = "'''"\nimport b""",
        "x = f'{y['import a']}'\nimport b",
        'x = f"{\ny["import a"]}"\nimport b',
        'x = rf"""{y["""\nimport a\n"""]}"""\nimport b',
        "x = f'{y:{z}}' + f\"{y['a']}\"\nimport b",
        'def f():\n    """Use it.\n\n    import a\n    """\n    import b',
        "'''It's \"\"\" here.\nimport a'''\nimport b",
        "import a, \\\n    b\nimport \\\n    c\nfrom d \\\n    import e\nfrom \\\r\n    f import g\r\n",
        "# A path ends with \\\nimport b\nx = 'a \\\nimport c'",
        "if TYPE_CHECKING:\n    from a import (\n        b,\n    )\n    import c\nelse: b = None",
        "if TYPE_CHECKING: from a import b\nif typing.TYPE_CHECKING: import c; import d",
    ],
)
def test_the_scan_and_the_parser_agree(tmp_path: Path, source: str) -> None:
    """Requirement: a wrong scan would leave out a test in silence, so an unclear text goes to the parser."""
    scan = HelperImports.statements(source.encode())
    wanted, unsure = HelperImports(tmp_path, set(), [])._parsed(source.encode())
    assert scan is None or (sorted(scan[0]), scan[1]) == (sorted(wanted), unsure)


@pytest.mark.parametrize(
    "source",
    ["import_module(name)", "exec(code)", "print 1\nimport a", "import {{ name }}", "import é", "import a\rimport b"],
)
def test_the_parser_decides_unclear_files(source: str) -> None:
    """Requirement: Python 2, templates, loaders and other letters go to the parser."""
    assert HelperImports.statements(source.encode()) is None


def _linked(root: Path, links: dict[str, str]) -> None:
    for name, target in links.items():
        (root / name).unlink(missing_ok=True)
        (root / name).symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("changed", ["shared/calls.py", "shared/more/pets.json"])
def test_a_linked_folder_inside_a_test_folder_counts(tmp_path: Path, changed: str) -> None:
    """Requirement: A helper or data file below a linked folder brings the tests of the test folder back."""
    test = "from kit.calls import get\nopen('tests/kit/more/pets.json')"
    _write(tmp_path, {"tests/test_api.py": test, "shared/calls.py": "get = 1", "shared/more/pets.json": "[]"})
    _linked(tmp_path, {"tests/kit": "../shared"})
    before = _hash(tmp_path, "tests/test_api.py")
    assert before is not None
    _write(tmp_path, {changed: "[1]"})
    assert _hash(tmp_path, "tests/test_api.py") != before


def test_a_link_to_another_known_folder_counts(tmp_path: Path) -> None:
    """Requirement: A link that moves to a folder that already counts brings the tests back."""
    _write(tmp_path, {"tests/test_api.py": "", "v1/pets.json": "[1]", "v2/pets.json": "[2]"})
    _linked(tmp_path, {"tests/a": "../v1", "tests/b": "../v2", "tests/data": "../v1"})
    before = _hash(tmp_path, "tests/test_api.py")
    _linked(tmp_path, {"tests/data": "../v2"})
    assert before is not None and _hash(tmp_path, "tests/test_api.py") != before


@pytest.mark.parametrize(("target", "known"), [(".", True), ("deep", True), ("..", False)])
def test_a_link_around_the_test_folder_ends(tmp_path: Path, target: str, known: bool) -> None:
    """Requirement: A link in a circle ends. A link to a folder around the tests makes them always run."""
    _write(tmp_path, {"tests/test_api.py": "", "tests/deep/pets.json": "[]"})
    _linked(tmp_path, {"tests/again": target})
    assert (_hash(tmp_path, "tests/test_api.py") is not None) == known
