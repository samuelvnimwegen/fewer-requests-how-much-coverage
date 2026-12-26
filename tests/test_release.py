import os
import shlex
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.suite.watch import SuiteJoin, Watch


def test_version_comes_from_the_installed_distribution(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--version"])
    assert stopped.value.code == 0
    assert capsys.readouterr().out == f"lesstests {version('lesstests')}\n"


@pytest.mark.parametrize("name", ["", *(command.name for command in cli.COMMANDS)])
def test_help_works_without_a_recording_or_a_server(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main([*name.split(), "--help"])
    assert stopped.value.code == 0
    assert f"usage: lesstests {name}" in capsys.readouterr().out


def test_wheel_command_needs_no_pythonpath_or_plugin_autoload(tmp_path: Path) -> None:
    folder = tmp_path / "run with spaces"
    with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", 8765), folder) as watch:
        command = shlex.split(watch.installed_pytest)
        assert command[:3] == ["python", "-m", "pytest"]
        assert shlex.split(watch.pytest_arguments)[-1] == str(folder / "marks.jsonl")
    (tmp_path / "test_api.py").write_text("def test_api(): pass\n")
    environment = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    environment.pop("PYTHONPATH", None)
    subprocess.run([sys.executable, *command[1:]], cwd=tmp_path, env=environment, check=True)
    (mark,) = SuiteJoin.read(folder / "marks.jsonl").marks
    assert (mark.test, mark.outcome) == ("test_api.py::test_api", "passed")


def test_plugin_makes_missing_directories_and_reports_unwritable_paths(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("def test_api(): pass\n")
    command = [sys.executable, "-m", "pytest", "-p", "lesstests.suite.plugin", "--lesstests-marks"]
    subprocess.run([*command, "new/marks.jsonl"], cwd=tmp_path, check=True)
    assert (tmp_path / "new/marks.jsonl").is_file()
    result = subprocess.run([*command, "new"], cwd=tmp_path, text=True, capture_output=True, check=False)
    assert result.returncode != 0
    assert "Cannot write --lesstests-marks" in result.stderr
    assert "INTERNALERROR" not in result.stderr


def test_proxy_rejects_a_loop_and_invalid_ports(tmp_path: Path) -> None:
    for address in ("65536", "http://localhost:8765"):
        with pytest.raises(SystemExit):
            cli.main(["watch", "--listen", address, "--upstream", "8765", "--out", str(tmp_path)])
    with pytest.raises(SystemExit, match="different addresses"):
        cli.main(["watch", "--listen", "8765", "--upstream", "127.0.0.1:8765", "--out", str(tmp_path)])


def test_wrong_recording_and_missing_file_give_instructions(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "exchanges.jsonl"
    args = ["reduce", "--recording", str(path), "--out", str(tmp_path)]
    with pytest.raises(SystemExit):
        cli.main(args)
    assert str(path) in capsys.readouterr().err
    path.write_text('{"ns": 1}\n')
    with pytest.raises(SystemExit, match="lesstests join"):
        cli.main(args)


def test_repair_explains_bad_inputs_and_unusable_reports(tmp_path: Path) -> None:
    path = tmp_path / "tests.txt"
    path.touch()
    args = ["repair", "--order", str(path), "--kept", str(path), "--out", str(tmp_path), "--run", "false"]
    with pytest.raises(SystemExit, match="empty"):
        cli.main(args)
    path.write_text("test_counter.py::test_increment\n")
    with pytest.raises(SystemExit, match="--scope"):
        cli.main([*args, "--scope", "["])
    with pytest.raises(SystemExit, match="logs in"):
        cli.main(args)
