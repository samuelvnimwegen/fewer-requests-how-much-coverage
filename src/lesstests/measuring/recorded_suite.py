"""A recorded suite with its pick, ready to run again."""

from pathlib import Path

from lesstests.running.journal import RunSettings
from lesstests.running.suite_runner import SuiteRunner
from lesstests.traffic.recording import NameList, SuiteRecording


class RecordedSuite:
    """The original run, the current pick and the runner for both measurements."""

    def __init__(self, folder: Path) -> None:
        """Prefer the repaired pick when it exists.

        Raises:
            ValueError: If the pick contains a test that did not pass in this recording.
        """
        self.recording = SuiteRecording.load(folder)
        self.runner = SuiteRunner(RunSettings(**self.recording.settings))
        self.passed = [test.name for test in self.recording.passed]
        repaired = folder / "repaired.txt"
        path = repaired if repaired.exists() else folder / "kept.txt"
        self.pick = NameList.read(path)
        if unknown := set(self.pick) - set(self.passed):
            raise ValueError(f"{min(unknown)} did not pass in this recording.")
