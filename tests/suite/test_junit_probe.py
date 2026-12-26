import json
import os
import sys
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.subject.java import JavaHelpers, JUnitLauncher
from lesstests.suite.layout import Call, SuiteRecording


def test_compiled_method_uses_one_helper_and_a_new_process_for_each_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project with spaces"
    project.mkdir()
    compiled: list[Path] = []
    classes = "test classes"
    libraries = tmp_path / "lib's" / "*"
    classpath = os.pathsep.join([classes, str(libraries)])

    def compile_helpers(self: JavaHelpers, javac: str, paths: str) -> None:
        assert self.sources == JUnitLauncher.HELPERS
        assert javac == "javac"
        assert paths == os.pathsep.join([str(project / classes), str(libraries)])
        assert self.output.exists()
        compiled.append(self.output)

    monkeypatch.setattr(JavaHelpers, "compile", compile_helpers)
    java = tmp_path / "java"
    java.write_text(
        f"#!{sys.executable}\n"
        + """
import http.client, os, sys
from pathlib import Path
assert sys.argv[1] == "-cp"
helper, classes, libraries = sys.argv[2].split(os.pathsep)
assert Path(helper).is_dir() and Path(classes) == Path.cwd() / "test classes"
assert libraries.endswith("lib's/*")
assert sys.argv[3:6] == ["lesstests.LesstestsJUnit", "probe", "Pets$Nested#reads"]
connection = http.client.HTTPConnection("127.0.0.1", int(os.environ["API_PORT"]))
connection.request("GET", "/pets")
tag = "<failure/>" if connection.getresponse().status != 200 else ""
connection.close()
Path(sys.argv[6]).write_text(f'<testcase classname="Pets$Nested" name="reads">{tag}</testcase>')
"""
    )
    java.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    test = "Pets$Nested#reads"
    path = tmp_path / "suite.jsonl"
    SuiteRecording([test], {test: "passed"}, [Call(test, "GET", "/pets", 200)]).save(path)
    out = tmp_path / "probe reports"
    main(["looks", "--junit-classpath", classpath, "--cwd", str(project), "--recording", str(path), "--out", str(out)])
    assert len(compiled) == 1 and not compiled[0].exists()
    data = json.loads((out / "looks.json").read_text())
    assert data["runs"] == 3
    assert [row["change"] for row in data["tests"][test]["checks"]] == ["status"]


@pytest.mark.parametrize(
    "extra",
    [
        ["--junit-classpath", ""],
        ["--junit-classpath", "a/{tests}/classes"],
        ["--junit-classpath", "out", "--ids", "pytest"],
        ["--junit-classpath", "out", "--run", "false"],
        [],
    ],
)
def test_bad_runner_settings_stop_before_compiling(extra: list[str], tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["looks", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path / "out"), *extra])
    assert stopped.value.code == 2
    assert not (tmp_path / "out").exists()
