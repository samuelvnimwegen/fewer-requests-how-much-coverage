from pathlib import Path
from unittest.mock import patch

import pytest

from lesstests.record.discovery import ResumeDiscovery
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, JUnitSuite, MavenProject, Outcome


def _built(folder: Path) -> tuple[Recording, MavenProject, list[JavaTest]]:
    source = folder / "source"
    source.mkdir()
    rec = Recording(folder / "rec")
    project = MavenProject(source, rec.project_folder)
    tests = [JavaTest(f"small.{package}.Api", "get") for package in ("cats", "dogs")]
    for test in tests:
        path = (project.test_roots[0] / Path(*test.class_name.split("."))).with_suffix(".class")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\xca\xfe\xba\xbe")
        rec.save(RecordedTest(test, Outcome.PASSED, 1))
    jar = folder / "tests.jar"
    jar.write_bytes(b"dependency")
    (project.workdir / "classpath.txt").write_text(str(jar))
    return rec, project, tests


@pytest.mark.parametrize("damage", ["missing", "truncated"])
def test_a_partial_junit_build_must_not_look_like_a_smaller_suite(tmp_path: Path, damage: str) -> None:
    rec, project, tests = _built(tmp_path)
    suite = JUnitSuite(project, "small")
    with patch.object(suite, "tests", return_value=tests) as discover:
        assert ResumeDiscovery.tests(project.source, project, (), suite, rec) == tests
        path = project.test_roots[0] / "small/cats/Api.class"
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes(b"broken")
        assert ResumeDiscovery.tests(project.source, project, (), suite, rec) is None
        discover.assert_called_once()


@pytest.mark.parametrize("damage", ["missing", "empty"])
def test_a_missing_jar_forces_a_rebuild(tmp_path: Path, damage: str) -> None:
    _, project, _ = _built(tmp_path)
    assert ResumeDiscovery.matches(project.source, project, ())
    jar = tmp_path / "tests.jar"
    if damage == "missing":
        jar.unlink()
    else:
        jar.write_bytes(b"")
    assert not ResumeDiscovery.matches(project.source, project, ())


def test_an_empty_maven_dependency_file_is_not_a_complete_classpath(tmp_path: Path) -> None:
    _, project, _ = _built(tmp_path)
    (project.workdir / "classpath.txt").write_text("\n")
    assert not ResumeDiscovery.matches(project.source, project, ())
