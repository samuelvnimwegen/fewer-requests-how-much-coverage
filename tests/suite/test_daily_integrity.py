import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lesstests.suite.daily_jvm import DailyJvm
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.watch import Watch


@pytest.mark.parametrize("damage", ["missing", "edit", "merge"])
def test_damaged_daily_plan_is_rejected_before_selecting_tests(tmp_path: Path, damage: str) -> None:
    plan = {
        "version": 1,
        "recorded": 1,
        "sources": {"Api#one": "a" * 64, "Api#two": "b" * 64, "Api#copy": "c" * 64},
        "dropped": {"Api#copy": ["Api#one"]},
    }
    text = json.dumps(plan, sort_keys=True, indent=1)
    if damage != "missing":
        text = DailyPlan.encode(plan)
        text = text.replace('"Api#one"', '"Api#two"', 1) if damage == "edit" else '{"dropped": {},' + text[1:]
    path = tmp_path / "daily.json"
    path.write_text(text)
    with pytest.raises(ValueError, match="Make the plan again"):
        DailyPlan(path)
    with pytest.raises(ValueError, match="Make the plan again"):
        DailyJvm(path, "junit")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "lesstests.suite.plugin", "--lesstests-daily", str(path)],
        cwd=tmp_path,
        env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"),
        capture_output=True,
        text=True,
    )
    assert result.returncode == pytest.ExitCode.USAGE_ERROR and "Make the plan again" in result.stderr
    if node := shutil.which("node"):
        js = subprocess.run(
            [node, Watch.plugin_folder() / "run.cjs", "jest", "--daily", str(path)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        assert js.returncode and "Make the plan again" in js.stderr
