"""Runs a test command behind the proxy and notes which test sent which request."""

import os
import shlex
import subprocess
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from lesstests.running.boundaries import TestBoundaryServer
from lesstests.running.journal import RunJournal, RunSettings
from lesstests.running.proxy import RecordingProxy, ResponseChange
from lesstests.traffic.recording import NameList, SuiteRecording


@dataclass(slots=True)
class SuiteRunner:
    """Runs the whole suite or some of its tests, and gives back a recording."""

    HOOKS = Path(__file__).parents[1] / "hooks"

    settings: RunSettings

    def run(self, only: Sequence[str] | None = None, change: ResponseChange | None = None) -> SuiteRecording:
        """Run the test command once.

        Args:
            only: The tests to run. The hook in the test runner leaves out every other test.
            change: Replaces answers on their way to the test.

        Returns:
            The recording of this run. A run without a usable recording raises a RuntimeError.
        """
        journal = RunJournal(self.settings)
        with (
            RecordingProxy(self.settings.port, self.settings.upstream, journal, change) as proxy,
            TestBoundaryServer(journal) as boundaries,
            TemporaryDirectory() as folder,
        ):
            environment = self._environment(proxy.url, boundaries.url)
            environment.pop("LESSTESTS_ONLY", None)
            if only is not None:
                chosen = Path(folder) / "only.txt"
                NameList.write(chosen, only)
                environment["LESSTESTS_ONLY"] = str(chosen)
            command = [part.replace("{proxy}", proxy.url) for part in self.settings.command]
            started = time.monotonic()
            status = subprocess.run(command, env=environment).returncode
            seconds = time.monotonic() - started
        self._check(journal, only, status)
        settings: dict[str, Any] = asdict(self.settings)
        return SuiteRecording(list(journal.tests.values()), settings, seconds, journal.resets, journal.outside)

    def _environment(self, proxy: str, boundaries: str) -> dict[str, str]:
        """Tell the tests where the proxy is, and load the pytest hook when the command is pytest.

        Returns:
            The environment of the test command.
        """
        paths = [str(self.HOOKS), os.environ.get("PYTHONPATH", "")]
        return os.environ | {
            "LESSTESTS_PROXY": proxy,
            "LESSTESTS_CONTROL": boundaries,
            "PYTHONPATH": os.pathsep.join(filter(None, paths)),
            "PYTEST_PLUGINS": ",".join(filter(None, ["lesstests_pytest", os.environ.get("PYTEST_PLUGINS", "")])),
        }

    def _check(self, journal: RunJournal, only: Sequence[str] | None, status: int) -> None:
        """Refuse a run that cannot be trusted.

        Raises:
            RuntimeError: If the run broke off, overlapped, or did not listen to lesstests.
        """
        command = shlex.join(self.settings.command)
        unfinished = journal.owner()
        if journal.broken:
            raise RuntimeError(journal.broken)
        if unfinished:
            raise RuntimeError(f"The run stopped during {unfinished.name} with exit code {status}.")
        if status < 0:
            raise RuntimeError(f"Signal {-status} stopped `{command}` before the end.")
        if not journal.tests:
            raise RuntimeError(
                f"No test reported to lesstests and `{command}` gave exit code {status}. "
                "Look for an error above. If it did run tests, load the hook of docs/runners.md."
            )
        if only is not None and (extra := journal.tests.keys() - set(only)):
            raise RuntimeError(f"The runner also ran {len(extra)} tests that were not asked for, such as {min(extra)}.")
