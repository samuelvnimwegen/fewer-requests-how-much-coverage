import shutil
import subprocess
from pathlib import Path

from lesstests.suite.jvm import SUPPORT


class JavaHarness:
    """Compiles small Java programs against one compiled copy of the recording classes."""

    def __init__(self, classes: Path) -> None:
        """Compile the recording classes into this folder."""
        self._classes = classes
        self._javac(classes, SUPPORT / "SuiteMark.java", SUPPORT / "SpringCalls.java")

    def compile(self, source: Path, folder: Path) -> None:
        """Compile a program into the folder, next to a copy of the recording classes."""
        shutil.copytree(self._classes, folder, dirs_exist_ok=True)
        self._javac(folder, source)

    @staticmethod
    def _javac(folder: Path, *sources: Path) -> None:
        subprocess.run(["javac", "-cp", folder, "-implicit:none", "-d", folder, *sources], check=True)
