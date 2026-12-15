"""Load exact tool revisions into a temporary directory."""

import atexit
import io
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path


class ToolSource:
    """Provide the pinned scoring and recorder code."""

    MEASURER = "e5835fd334cf54120d17df6fcaf6bb22ef23c355"
    RECORDER = "15d5123a32db00a84df9c98522bf3f598c897a44"
    ROOT = Path(__file__).resolve().parents[1]

    @classmethod
    def load(cls, pin: str) -> Path:
        """Extract the checked source directory for a pinned commit.

        Returns:
            The path of the extracted source directory.

        Raises:
            SystemExit: If Git cannot resolve the full pin.
            ValueError: If the expected Booker registry boundary is missing.
        """
        repo = cls.ROOT.parent
        try:
            actual = subprocess.check_output(
                ["git", "-C", str(repo), "rev-parse", "--verify", f"{pin}^{{commit}}"],
                text=True,
                stderr=subprocess.PIPE,
            ).strip()
        except subprocess.CalledProcessError:
            raise SystemExit(
                f"Git object {pin} is missing. Run from a full clone of the tool repository with the pinned branches."
            ) from None
        if actual != pin:
            raise SystemExit(f"Unexpected commit for {pin}")

        data = subprocess.check_output(["git", "-C", str(repo), "archive", pin, "src/lesstests"])
        scratch = tempfile.TemporaryDirectory()
        atexit.register(scratch.cleanup)
        tree = Path(scratch.name)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            archive.extractall(tree, filter="data")
        if pin == cls.RECORDER:
            registry = tree / "src/lesstests/subject/subjects.py"
            text = registry.read_text()
            start = re.search(r"(?m)^@dataclass[^\n]*\nclass LiveSubject", text)
            if start is None:
                raise ValueError("The recorder registry has no expected boundary")
            registry.write_text(text[: start.start()].rstrip() + "\n\n")
            subprocess.run(
                ["git", "apply", "--whitespace=nowarn", str(cls.ROOT / "provenance/booker.patch")],
                cwd=tree,
                check=True,
            )
        return tree / "src"
