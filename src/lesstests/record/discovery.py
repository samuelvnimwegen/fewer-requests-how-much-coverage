"""Find the current tests before deciding whether Record needs a fresh build."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.subject.java import BuiltProject, GradleProject, JavaSuite, JavaTest, JUnitSuite, Overlay, SuiteFinder


class ResumeDiscovery:
    """Read TestNG sources directly or ask JUnit in a matching project copy."""

    @classmethod
    def tests(
        cls, source: Path, project: BuiltProject, overlays: tuple[Overlay, ...], suite: SuiteFinder
    ) -> list[JavaTest] | None:
        """Discover without building when the available files allow it.

        Returns:
            The tests or None to fall back to normal preparation.
        """
        if isinstance(suite, JavaSuite):
            current = JavaSuite(source, suite.package)
            for overlay in overlays:
                if source / overlay.target == current.folder:
                    with TemporaryDirectory() as folder:
                        overlay.apply(Path(folder))
                        return JavaSuite(Path(folder), suite.package).tests()
            return current.tests()
        if isinstance(suite, JUnitSuite) and not overlays and project.workdir.is_dir():
            ignored = {"build", ".gradle", ".git"} if isinstance(project, GradleProject) else {"target", ".git"}
            try:
                if cls._inputs(source, ignored) == cls._inputs(project.workdir, ignored, copy=True):
                    return suite.tests()
            except (OSError, RuntimeError):
                # A missing classpath or a broken discovery helper needs a clean build.
                return None
        return None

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
