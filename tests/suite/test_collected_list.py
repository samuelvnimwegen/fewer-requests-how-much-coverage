import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from lesstests.suite.watch import Watch


def _run(folder: Path, ids: list[str], *extra: str) -> subprocess.CompletedProcess[str]:
    (folder / "test_api.py").write_text("""
import pytest
from pathlib import Path

@pytest.mark.parametrize("route", ["GET /pets", "GET /pets/1", "GET /books"])
def test_get(route):
    with Path("seen").open("a") as out:
        print(route, file=out)
""")
    (folder / "pick").write_text("".join(test + "\n" for test in ids))
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "lesstests_select",
            "--lesstests-file",
            "pick",
            "--junitxml=report.xml",
            *extra,
        ],
        env={**os.environ, "PYTHONPATH": str(Watch.plugin_folder())},
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )


ONE = "test_api.py::test_get[GET /pets]"
TWO = "test_api.py::test_get[GET /books]"


def test_generated_tests_use_exact_ids_in_pick_order(tmp_path: Path) -> None:
    result = _run(tmp_path, [TWO, ONE])
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "seen").read_text().splitlines() == ["GET /books", "GET /pets"]
    cases = ET.parse(tmp_path / "report.xml").iter("testcase")
    assert [case.get("name") for case in cases] == [test.partition("::")[2] for test in [TWO, ONE]]


@pytest.mark.parametrize(
    ("ids", "args"),
    [
        ([], []),
        ([ONE, ONE], []),
        ([ONE, "test_api.py::missing"], []),
        ([ONE], ["--keep-duplicates", "test_api.py", "test_api.py"]),
        ([ONE], ["-n", "2"]),
    ],
)
def test_uncertain_selection_never_starts_a_test(tmp_path: Path, ids: list[str], args: list[str]) -> None:
    result = _run(tmp_path, ids, *args)
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, result.stdout + result.stderr
    assert "--lesstests-file" in result.stderr
    assert not (tmp_path / "seen").exists()


def test_a_later_reordering_plugin_invalidates_the_pick(tmp_path: Path) -> None:
    (tmp_path / "conftest.py").write_text("""
import pytest

@pytest.hookimpl(wrapper=True)
def pytest_collection_modifyitems(items):
    yield
    items.reverse()
""")
    result = _run(tmp_path, [TWO, ONE])
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "final collection" in result.stderr
    assert not (tmp_path / "seen").exists()
