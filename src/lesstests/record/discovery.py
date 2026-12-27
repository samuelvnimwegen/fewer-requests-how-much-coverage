"""Find the current tests before deciding whether Record needs a fresh build."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.record.recording_storage import Recording
from lesstests.subject.java import (
    BuiltProject,
    GradleProject,
    JavaSuite,
    JavaTest,
    JUnitSuite,
    MavenProject,
    Overlay,
    SuiteFinder,
)


class ResumeDiscovery:
    """Read TestNG sources directly or ask JUnit in a matching project copy."""

    @classmethod
    def tests(
        cls,
        source: Path,
        project: BuiltProject,
        overlays: tuple[Overlay, ...],
        suite: SuiteFinder,
        recording: Recording | None = None,
    ) -> list[JavaTest] | None:
        """Discover without building when the available files allow it.

        Returns:
            The tests or None to fall back to normal preparation.
        """
        if recording is not None and not cls._has_classes(project, recording):
            return None
        if isinstance(suite, JavaSuite):
            current = JavaSuite(source, suite.package)
            for overlay in overlays:
                if source / overlay.target == current.folder:
                    with TemporaryDirectory() as folder:
                        overlay.apply(Path(folder))
                        return JavaSuite(Path(folder), suite.package).tests()
            return current.tests()
        if isinstance(suite, JUnitSuite) and cls.matches(source, project, overlays):
            try:
                return suite.tests()
            except (OSError, RuntimeError):
                # A broken discovery helper needs a clean build.
                return None
        return None

    @staticmethod
    def _has_classes(project: BuiltProject, recording: Recording) -> bool:
        """Check each recorded class before JUnit can mistake a partial build for a smaller suite.

        Returns:
            Whether the build still has a class file for every recorded test.
        """
        try:
            roots = project.test_roots
            names = {JavaTest.from_id(path.stem).class_name for path in recording.tests_folder.glob("*.json")}
            for name in names:
                relative = Path(*name.split(".")).with_suffix(".class")
                path = next((root / relative for root in roots if (root / relative).is_file()), None)
                if path is None:
                    return False
                with path.open("rb") as stream:
                    if stream.read(4) != b"\xca\xfe\xba\xbe":
                        return False
        except (OSError, ValueError):
            return False
        return True

    @classmethod
    def matches(cls, source: Path, project: BuiltProject, overlays: tuple[Overlay, ...]) -> bool:
        """Check that later commands still have the compiled copy of these inputs.

        Returns:
            True when the build outputs are present and all copied inputs match.
        """
        ignored = {"build", ".gradle", ".git"} if isinstance(project, GradleProject) else {"target", ".git"}
        try:
            classpath = project.classpath
            if not classpath or not any(
                path.is_file() for root in project.test_roots for path in root.rglob("*.class")
            ):
                return False
            if isinstance(project, MavenProject) and not (project.workdir / "classpath.txt").read_text().strip():
                return False
            for entry in classpath.split(os.pathsep):
                if entry.lower().endswith(".jar"):
                    jar = project.run_folder / entry
                    if not jar.is_file() or not jar.stat().st_size:
                        return False
            expected = cls._inputs(source, ignored)
            if overlays:
                with TemporaryDirectory() as folder:
                    for overlay in overlays:
                        overlay.apply(Path(folder))
                        expected = {p: value for p, value in expected.items() if not p.is_relative_to(overlay.target)}
                    expected.update(cls._inputs(Path(folder), set()))
            return expected == cls._inputs(project.workdir, ignored, copy=True)
        except (OSError, ValueError):
            return False

    @staticmethod
    def _inputs(root: Path, ignored: set[str], copy: bool = False) -> dict[Path, bytes]:
        generated = {
            "lesstests-classes",
            "lesstests-tests.tsv",
            "classpath.txt",
            "lesstests-classpath.txt",
            "lesstests-test-roots.txt",
            "lesstests-java.txt",
            "lesstests-jvm-args.txt",
            "lesstests-root.txt",
            "lesstests-run-folder.txt",
        }

        def unreadable(error: OSError) -> None:
            raise error

        files = {}
        for folder, dirs, names in root.walk(on_error=unreadable):
            skip = ignored | generated if copy and folder == root else ignored
            dirs[:] = [name for name in dirs if name not in skip]
            for name in set(names) - skip:
                path = folder / name
                with path.open("rb") as stream:
                    files[path.relative_to(root)] = hashlib.file_digest(stream, "sha256").digest()
        return files
