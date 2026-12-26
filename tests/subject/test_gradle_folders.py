from pathlib import Path
from unittest.mock import patch

from lesstests.record.discovery import ResumeDiscovery
from lesstests.subject.java import GradleProject


def test_discovery_uses_the_gradle_test_task_folder_even_after_a_move(tmp_path: Path) -> None:
    source, old, moved = (tmp_path / name for name in ("source", "old", "new"))
    source.mkdir()
    folder = old / "services" / "api" / "fixtures"
    folder.mkdir(parents=True)
    (old / "lesstests-root.txt").write_text(str(old))
    (old / "lesstests-run-folder.txt").write_text(str(folder))
    old.rename(moved)
    project = GradleProject(source, moved, ":checks")
    assert project.run_folder == moved / "services" / "api" / "fixtures"
    assert "testTask.get().workingDir" in GradleProject.INIT_SCRIPT.read_text()


def test_a_gradle_run_folder_is_build_output_on_resume(tmp_path: Path) -> None:
    source, copy = tmp_path / "source", tmp_path / "copy"
    source.mkdir()
    classes = copy / "build" / "tests"
    classes.mkdir(parents=True)
    (classes / "Api.class").touch()
    (copy / "lesstests-run-folder.txt").write_text(str(copy))
    (copy / "lesstests-test-roots.txt").write_text(str(classes))
    (copy / "lesstests-classpath.txt").write_text(str(classes))
    assert ResumeDiscovery.matches(source, GradleProject(source, copy, ":checks"), ())


def test_root_project_has_one_colon_before_the_task(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    with patch("lesstests.subject.java.subprocess.run") as run:
        run.return_value.returncode = 0
        GradleProject(source, tmp_path / "copy", ":").prepare()
    command = run.call_args.args[0]
    assert "-Plesstests.module=:" in command
    assert command[-1] == ":lesstestsClasspath"
