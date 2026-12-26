"""Keep previous results separate from the current run."""

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import mkdtemp


@contextmanager
def exclusive_output(folder: Path) -> Generator[None]:
    """Lock the output directory when the platform and file system support it.

    Raises:
        ValueError: If another command already holds the directory lock.
    """
    folder.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:
        yield
        return
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError(f"Another command is already writing to {folder}. Wait or use another folder.") from error
        except OSError:
            # Some file systems do not support locking directories.
            pass
        yield
    finally:
        os.close(descriptor)


class PreviousResults:
    """Move the outputs of an earlier command aside without discarding its evidence."""

    def __init__(self, folder: Path) -> None:
        """Choose the output folder. Create an archive only when needed."""
        self.folder = folder
        self.archive: Path | None = None

    def keep(self, path: Path) -> None:
        """Move one existing output to the same relative path under a fresh archive."""
        if not path.exists() or path.is_symlink():
            return
        if self.archive is None:
            self.archive = Path(mkdtemp(prefix="previous-", dir=self.folder))
        target = self.archive / path.relative_to(self.folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        path.rename(target)
