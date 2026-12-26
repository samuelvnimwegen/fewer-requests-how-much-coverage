"""Keep previous results separate from the current run."""

from pathlib import Path
from tempfile import mkdtemp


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
