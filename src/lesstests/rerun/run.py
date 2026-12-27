"""Runs the tests of a recording again, in a given order, under one reset policy, and times the resets."""

import json
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from lesstests.privacy import write_private
from lesstests.record.policies import ResetPolicies
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import ResetTime
from lesstests.record.recording_storage import Recording
from lesstests.record.test_recorder import Recorder
from lesstests.rerun.order import RunOrder
from lesstests.subject.subjects import Runners, SuiteCatalog


@dataclass(slots=True)
class RunLog:
    """What one run under a reset policy cost: each reset, each test and the whole run, in seconds.

    `repeats` holds the first run of each test that ran twice. Its second run is the one in the records.
    """

    policy: str
    order: RunOrder
    resets: list[ResetTime]
    test_seconds: dict[str, float]
    seconds: float
    repeats: list[RecordedTest] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Turn the log into JSON friendly data, with the tests in the order they ran.

        Returns:
            The log as a dict.
        """
        return {
            "policy": self.policy,
            "tests": len(self.order.tests),
            "resets": len(self.resets),
            "seconds": round(self.seconds, 3),
            "reset_seconds": [{"before": reset.before.id, "seconds": round(reset.seconds, 3)} for reset in self.resets],
            "test_seconds": [{"test": test.id, "seconds": self.test_seconds[test.id]} for test in self.order.tests],
            "repeated": [
                {
                    "test": first.test.id,
                    "first_outcome": first.outcome.value,
                    "seconds": round(first.seconds, 3),
                    "requests": first.requests,
                }
                for first in self.repeats
            ],
        }

    def save(self, path: Path) -> None:
        """Write the log as JSON."""
        write_private(path, json.dumps(self.to_dict(), indent=1))


class ToolCommit:
    """The git commit of the tool's own code, for the meta of a run."""

    UNKNOWN: ClassVar[str] = "unknown, the tool does not run from a git checkout"

    @classmethod
    def of(cls, folder: Path = Path(__file__).parent) -> str:
        """Ask git for the commit of the checkout that holds `folder`. A missing git counts as no checkout.

        Git walks up to any repository above `folder`. So the folder must also hold files that repository tracks,
        or a tool installed in the ignored `.venv` of another project would name that project's commit.

        Returns:
            The commit hash, or `UNKNOWN`.
        """
        git = ["git", "-C", str(folder)]
        try:
            tracked = subprocess.run(
                [*git, "ls-files", "--error-unmatch", "."], capture_output=True, timeout=10, check=False
            )
            done = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return cls.UNKNOWN
        commit = done.stdout.strip()
        return commit if tracked.returncode == 0 and done.returncode == 0 and commit else cls.UNKNOWN


class PolicyRun:
    """Runs the tests of a recording again, each alone in its own JVM, under one reset policy.

    The tests run from the recording's compiled copy, so the run folder has no `project/` of its own.
    """

    LOG: ClassVar[str] = "run.json"
    ORDER: ClassVar[str] = "order.txt"
    KEPT_FACTS: ClassVar[tuple[str, ...]] = (
        "subject",
        "suite",
        "package",
        "project",
        "spec",
        "restcov_base_path",
    )

    def __init__(self, recording: Recording, out: Recording, policy: str, writes: frozenset[str] = frozenset()) -> None:
        """Name the recording to run from, the new run's folder, the policy and the requests that count as writes."""
        self._recording = recording
        self._out = out
        self._policy = policy
        self._writes = writes

    def run(
        self,
        order: RunOrder,
        env: dict[str, str],
        progress: Callable[[int, int, RecordedTest], None] | None = None,
    ) -> RunLog:
        """Start the service, run every test in order and write the log next to the records.

        Returns:
            The log.

        Raises:
            ValueError: If the folder already holds a run, since a resumed run would lose the traffic before the stop.
        """
        if self._out.has_meta:
            raise ValueError(f"{self._out.folder} already holds a run. Pick a new --out")
        meta = self._recording.meta()
        subject = SuiteCatalog.recorded(meta)
        copy = self._recording.project_folder
        project = subject.toolchain.project(copy, copy, ())
        connection = subject.connect(env)
        suite = subject.toolchain.suite(project, meta["package"], connection.settings)
        runner = Runners.of(subject, project, self._out.folder / "testng", connection.settings)
        policy = ResetPolicies.make(self._policy, self._recording, self._writes)
        recorder = Recorder(suite, runner, connection.service, connection.proxy, self._out, policy)
        facts = {key: meta[key] for key in self.KEPT_FACTS if key in meta} | subject.meta()
        facts |= {"recording": str(self._recording.folder), "copy": str(copy), "policy": self._policy}
        facts["tool_commit"] = ToolCommit.of()
        order.save(self._out.folder / self.ORDER)
        started = time.monotonic()
        recorder.run(facts, progress, list(order.tests))
        seconds = time.monotonic() - started
        test_seconds = {record.test.id: record.seconds for record in self._out.records()}
        log = RunLog(self._policy, order, recorder.resets, test_seconds, seconds, recorder.repeats)
        log.save(self._out.folder / self.LOG)
        return log
