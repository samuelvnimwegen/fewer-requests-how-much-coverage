import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.jvm import Listener
from lesstests.suite.watch import Watch


@pytest.mark.parametrize("jvm,code", [(True, None), (False, None), (True, "0"), (True, "1")])
def test_join_warns_only_for_a_missing_jvm_build_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], jvm: bool, code: str | None
) -> None:
    """A complete first plan alone cannot prove that the build ran the next one."""
    if jvm:
        (tmp_path / "lesstests.jar").touch()
    if code:
        (tmp_path / "build.status").write_text(code + "\n")
    mark = {"test": "PeopleTests#list", "start_ns": 10, "end_ns": 20, "outcome": "passed"}
    call = {"ns": 15, "method": "GET", "target": "/people", "status": 200, "request_body": "", "answer_body": ""}
    (tmp_path / "marks.jsonl").write_text(json.dumps(mark) + "\n")
    (tmp_path / "exchanges.jsonl").write_text(json.dumps(call) + "\n")

    cli.main(["join", "--run", str(tmp_path)])

    output = capsys.readouterr()
    assert "1 tests (1 passed)" in output.out
    assert (tmp_path / "suite.jsonl").is_file()
    assert ("between JVM test plans" in output.err) is (jvm and code is None)


@pytest.mark.parametrize("code", ["128", "137", "143", "not a code", ""])
def test_join_refuses_a_stopped_build_before_writing_a_suite(tmp_path: Path, code: str) -> None:
    (tmp_path / "lesstests.jar").touch()
    (tmp_path / "build.status").write_text(code)
    (tmp_path / "marks.jsonl").touch()
    (tmp_path / "exchanges.jsonl").touch()
    with pytest.raises(SystemExit, match="build.status"):
        cli.main(["join", "--run", str(tmp_path)])
    assert not (tmp_path / "suite.jsonl").exists()


@pytest.mark.parametrize("spring", [True, False])
def test_both_printed_commands_keep_the_build_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, spring: bool
) -> None:
    def serve(watch, ready):
        with watch:
            ready()

    monkeypatch.setattr(Watch, "serve", serve)
    monkeypatch.setattr(Listener, "build", lambda *args, **kwargs: None)
    folder = tmp_path / "job's run"
    folder.mkdir()
    status = folder / "build.status"
    status.write_text("0")
    options = ["--in-process"] if spring else ["--listen", "0", "--upstream", "1"]
    cli.main(["watch", "--runner", "junit", "--out", str(folder), *options])
    commands = capsys.readouterr().out.splitlines()[-2:]
    assert not status.exists()
    for executable, command in zip(["mvn", "gradlew"], commands, strict=True):
        binary = tmp_path / executable
        binary.write_text('#!/bin/sh\nexit "$CODE"\n')
        binary.chmod(0o700)
        for shell in ("sh", "bash", "zsh"):
            if not shutil.which(shell):
                continue
            for code in (0, 1, 137):
                env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", CODE=str(code))
                result = subprocess.run([shell, "-ec", command], cwd=tmp_path, env=env, check=False)
                assert result.returncode == code
                assert status.read_text() == f"{code}\n"
                if os.name == "posix":
                    assert status.stat().st_mode & 0o077 == 0
