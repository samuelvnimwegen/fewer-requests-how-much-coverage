import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.suite.daily_plan import DailyPlan

READER = "from pathlib import Path\n\nHERE = Path(__file__).parent\n\ndef test_kept(): {}\n\ndef test_copy(): pass\n"


class Project:
    """A small suite that records and replays with real pytest runs."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)

    def pytest(self, *args: str, sources: str = "1") -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", LESSTESTS_SOURCES=sources, PYTHONPATH=".")
        command = [sys.executable, "-m", "pytest", "-v", "-p", "lesstests.suite.plugin", *args]
        return subprocess.run(command, cwd=self.root, env=env, capture_output=True, text=True)

    def opened(self, *args: str, sources: str = "1") -> dict[str, str] | None:
        """Record without a proxy and give the files that the recording noted.

        Returns:
            The noted paths with their hashes, or None without a list.
        """
        result = self.pytest("--lesstests-in-process", "run/suite.jsonl", *args, sources=sources)
        assert result.returncode == 0, result.stdout
        return json.loads((self.root / "run/suite.jsonl").read_text().splitlines()[0]).get("opened")

    def plan(self) -> dict[str, Any]:
        """Record through marks and leave out the copy.

        Returns:
            The saved plan.
        """
        assert self.pytest("--lesstests-marks", "run/marks.jsonl", "tests/test_api.py").returncode == 0
        run = self.root / "run"
        with (run / "exchanges.jsonl").open("w") as log:
            for line in (run / "marks.jsonl").read_text().splitlines():
                call = {"ns": json.loads(line)["start_ns"], "method": "GET", "target": "/x", "status": 200}
                print(json.dumps(call), file=log)
        kept = run / "kept.txt"
        kept.write_text("tests/test_api.py::test_kept\n")
        cli.main(["join", "--run", str(run)])
        options = ["--out", str(run / "pick"), "--keep", str(kept), "--budgets", "50"]
        cli.main(["reduce", "--recording", str(run / "suite.jsonl"), *options])
        plan = ["--pick", str(run / "pick"), "--kept", str(kept), "--out", str(self.root / "daily.json")]
        cli.main(["daily", "--run", str(run), *plan])
        return json.loads((self.root / "daily.json").read_text())

    def left_out(self) -> int:
        """Replay the plan and compare it with the check that starts no runner.

        Returns:
            The number of tests left out.
        """
        result = self.pytest("--lesstests-daily", "daily.json", "tests/test_api.py")
        left = int(result.stdout.split(" left out")[0].rpartition(" ")[2])
        assert DailyPlan(self.root / "daily.json").stale(None) is (left == 0)
        return left


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


@pytest.mark.parametrize(
    ("body", "change"),
    [
        ("assert [p.read_text() for p in HERE.glob('test_case_*.py')]", {"tests/test_case_one.py": "LIMIT = 9"}),
        ("assert list(HERE.glob('test_case_*.py'))", {"tests/test_case_two.py": ""}),
        ("exec((HERE / 'test_case_one.py').read_bytes())", {"tests/test_case_one.py": "LIMIT = 9"}),
        ("import runpy; runpy.run_path(str(HERE / 'test_case_one.py'))", {"tests/test_case_one.py": "LIMIT = 9"}),
        ("assert (HERE.parent / 'docs/example.py').read_text()", {"docs/example.py": "LIMIT = 9"}),
        ("import pkgutil; pkgutil.get_data('docs', 'example.py')", {"docs/example.py": "LIMIT = 9"}),
        ("from importlib import resources as r; r.read_text('docs', 'example.py')", {"docs/example.py": "LIMIT = 9"}),
        ("import os; os.close(os.open('docs/example.py', os.O_RDONLY))", {"docs/example.py": "LIMIT = 9"}),
    ],
)
def test_a_python_file_read_as_data_brings_every_test_back(project: Project, body: str, change: dict[str, str]) -> None:
    """Requirement: An edit of a file that the recording read cannot leave a test out."""
    project.write(
        {
            "tests/test_case_one.py": "LIMIT = 5",
            "docs/example.py": "LIMIT = 5",
            "docs/other.py": "",
            "docs/__init__.py": "",
        }
    )
    project.write({"tests/test_api.py": READER.format(body)})
    assert project.plan()["dropped"]
    assert project.left_out() == 1
    project.write({"docs/other.py": "never read"})
    assert project.left_out() == 1
    project.write(change)
    assert project.left_out() == 0


def test_a_file_that_was_missing_counts_once_it_exists(project: Project) -> None:
    body = "\n    try: (HERE / 'test_local.py').read_text()\n    except FileNotFoundError: pass"
    project.write({"tests/test_api.py": READER.format(body)})
    project.plan()
    assert project.left_out() == 1
    project.write({"tests/test_local.py": ""})
    assert project.left_out() == 0


def test_only_relative_paths_inside_the_project_are_saved(project: Project, tmp_path_factory: Any) -> None:
    """Requirement: A recording never holds a path outside the project."""
    outside = tmp_path_factory.mktemp("private") / "secret.py"
    outside.write_text("")
    (project.root / "docs").mkdir()
    (project.root / "docs/link.py").symlink_to(outside)
    body = f"[Path(p).read_text() for p in ({str(outside)!r}, HERE.parent / 'docs/link.py', __file__)]"
    project.write({"tests/test_api.py": READER.format(body)})
    assert list(project.opened() or {}) == ["tests/test_api.py"]
    assert "secret" not in (project.root / "run/suite.jsonl").read_text()


def test_imports_tracebacks_and_own_output_stay_out(project: Project) -> None:
    """Requirement: Loading code is not reading data, so application code stays out as before."""
    body = (
        "\n    import inspect, logging, traceback, shop\n"
        "    assert inspect.getsource(shop)\n"
        "    try: shop.fail()\n"
        "    except ValueError: traceback.format_exc(); logging.exception('expected')\n"
        "    (HERE / 'made.py').write_text('x'); (HERE / 'made.py').read_text(); (HERE / 'made.py').unlink()"
    )
    project.write({"tests/test_api.py": READER.format(body), "shop.py": "def fail(): raise ValueError"})
    project.write({"tests/conftest.py": "import helper", "tests/helper.py": ""})
    assert project.opened() is None


def test_nothing_is_noted_without_a_daily_recording(project: Project) -> None:
    project.write({"tests/test_api.py": READER.format("(HERE / 'test_api.py').read_text()")})
    assert project.opened(sources="0") is None


def test_xdist_workers_share_their_files(project: Project) -> None:
    """Requirement: Files that only one worker read still count."""
    tests = "".join(f"def test_{i}(): open('docs/{i}.py').close()\n" for i in range(4))
    project.write({"tests/test_api.py": tests, **{f"docs/{i}.py": "" for i in range(4)}})
    assert sorted(project.opened("-p", "xdist", "-n", "2") or {}) == [f"docs/{i}.py" for i in range(4)]


def test_an_older_plan_keeps_the_present_rule(project: Project) -> None:
    project.write({"tests/test_api.py": READER.format("(HERE / 'test_case.py').read_text()"), "tests/test_case.py": ""})
    plan = project.plan()
    del plan["opened"]
    (project.root / "daily.json").write_text(DailyPlan.encode(plan))
    project.write({"tests/test_case.py": "changed"})
    assert project.left_out() == 1


@pytest.mark.parametrize("opened", [[], {"a.py": 1}, {"a.py": "short"}])
def test_a_malformed_list_is_refused(project: Project, opened: object) -> None:
    project.write({"tests/test_api.py": READER.format("pass")})
    plan = project.plan()
    (project.root / "daily.json").write_text(DailyPlan.encode(plan | {"opened": opened}))
    with pytest.raises(ValueError, match="Invalid daily plan"):
        DailyPlan(project.root / "daily.json")


def test_both_runs_name_the_opened_file_that_brings_every_test_back(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: A user can see which file cost the savings, who opened it and what to do."""
    body = "(HERE / 'test_page.py').read_text(); list(HERE.iterdir())"
    project.write({"tests/test_api.py": READER.format(body), "tests/test_page.py": "LIMIT = 5"})
    project.plan()
    opened = " A test, a helper or the application opened it while the suite was recorded, so all 2 tests {}run."
    opened += " Record again after this change."
    for name, change in {
        "tests/test_page.py": ("LIMIT = 9", "tests/test_page.py changed."),
        "tests/test_new.py": ("", "The names of the Python files in tests/ changed."),
    }.items():
        project.write({"tests/test_page.py": "LIMIT = 5", name: change[0]})
        capsys.readouterr()
        assert DailyPlan(project.root / "daily.json").stale(None)
        assert change[1] + opened.format("would ") in capsys.readouterr().out.splitlines()
        run = project.pytest("--lesstests-daily", "daily.json", "tests/test_api.py")
        assert change[1] + opened.format("") in run.stdout


def test_the_plan_warns_about_opened_files_that_change_often(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: Test files and application code get one line at once, with at most three names."""
    names = ["tests/test_a.py", "tests/b_test.py", "shop/a.py", "shop/b.py", "shop/c.py", "docs/example.py"]
    names.append("tests/plugins/one.py")
    project.write({"shop/__init__.py": "", **dict.fromkeys(names, "")})
    project.write({"tests/test_api.py": READER.format(f"[open(name).close() for name in {names}]")})
    project.plan()
    lines = [line for line in capsys.readouterr().out.splitlines() if "opened" in line]
    assert lines == [
        "An edit of shop/a.py, shop/b.py, shop/c.py or 2 more files brings back all tests, since the recorded suite "
        "opened them as data. See docs/daily.md#limits."
    ]


def test_the_plan_stays_quiet_about_normal_data_files(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    body = "open('docs/example.py').close(); open('tests/plugins/one.py').close(); list(HERE.iterdir())"
    project.write({"tests/test_api.py": READER.format(body), "docs/example.py": "", "tests/plugins/one.py": ""})
    assert len(project.plan()["opened"]) == 3
    assert "opened" not in capsys.readouterr().out
