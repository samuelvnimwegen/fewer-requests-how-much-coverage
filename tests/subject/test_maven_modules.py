import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from lesstests.subject.java import CompileError, MavenProject


@pytest.mark.parametrize("helpers", [False, True])
def test_a_maven_reactor_explains_which_module_to_build(tmp_path: Path, helpers: bool) -> None:
    source, copy = tmp_path / "source", tmp_path / "copy"
    source.mkdir()
    (source / "pom.xml").write_text("<project><modules><module>api</module><module>core</module></modules></project>")
    project = MavenProject(source, copy, helpers=(source / "Helper.java",) if helpers else ())

    def build(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        (copy / "classpath.txt").write_text("")
        for module in ["api", "core"]:
            compiled = copy / module / "target" / "test-classes"
            compiled.mkdir(parents=True, exist_ok=True)
            (compiled / "Api.class").touch()
            (copy / module / "classpath.txt").write_text("dep.jar")
        return subprocess.CompletedProcess([], 0, "", "")

    with (
        patch("lesstests.subject.java.subprocess.run", side_effect=build) as run,
        pytest.raises(CompileError, match="--project.*api.*core"),
    ):
        project.prepare()
    run.assert_called_once()
