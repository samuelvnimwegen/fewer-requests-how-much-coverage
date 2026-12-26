import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest


def test_source_archive_runs_the_guide_checks_and_counter_example(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    if not uv:
        pytest.skip("Building the source distribution requires uv")
    subprocess.run(
        [uv, "build", "--sdist", "--offline", "--out-dir", tmp_path],
        cwd=Path(__file__).parents[1],
        check=True,
    )
    (sdist,) = tmp_path.glob("lesstests-*.tar.gz")
    with tarfile.open(sdist) as archive:
        archive.extractall(tmp_path / "source", filter="data")
    (root,) = (tmp_path / "source").iterdir()
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    env.pop("PYTEST_ADDOPTS", None)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_guides.py::test_local_guide_links_still_resolve_after_moving_sections",
            "tests/test_guides.py::test_both_entry_points_offer_the_same_client_choices_before_the_first_run",
            "tests/suite/test_auto.py::test_auto_checks_a_real_pick_and_keeps_the_first_run",
        ],
        cwd=root,
        env=env,
        check=True,
    )
