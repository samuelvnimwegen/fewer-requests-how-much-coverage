"""The recording folder: the records of a suite and the files next to them."""

import json
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from lesstests.checkpoint import JsonCheckpoint
from lesstests.coverage.failures import Failure, FailureReports
from lesstests.coverage.jacoco import ServerCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import ResetPolicy
from lesstests.record.restcov_logs import RestCovLogFolder
from lesstests.subject.java import JavaTest, Outcome


class Recording:
    """A folder that holds one recorded suite.

    `tests/` has one JSON file per test. `restcov-logs/` has the same exchanges as RESTCov log files, one folder per
    test, so any group of tests can be measured by copying its folders together. A recording with code coverage also
    has `code-coverage/`: one JaCoCo dump per test, the idle dump, and the server's class files.
    """

    RUN_FACTS = frozenset({"tests", "started", "finished", "redo_skipped"})

    # Facts that are false when they're missing, so a resume compares them both ways.
    SWITCHES = frozenset({"code_coverage"})

    def __init__(self, folder: Path) -> None:
        """Point at the folder, which may not exist yet."""
        self.folder = folder

    @property
    def project_folder(self) -> Path:
        """Where Record keeps its compiled copy of the project."""
        return self.folder / "project"

    @property
    def tests_folder(self) -> Path:
        """Where the JSON records live."""
        return self.folder / "tests"

    @property
    def logs_folder(self) -> Path:
        """Where the RESTCov log folders live."""
        return self.folder / "restcov-logs"

    @property
    def code_folder(self) -> Path:
        """Where the code coverage of the server lives."""
        return self.folder / "code-coverage"

    @property
    def has_code_coverage(self) -> bool:
        """Whether the server ran with the JaCoCo agent."""
        return self.has_meta and bool(self.meta().get("code_coverage"))

    def exec_of(self, test: JavaTest) -> Path:
        """Find the JaCoCo dump of one test.

        Returns:
            The file path.
        """
        return self.code_folder / "exec" / f"{test.id}.exec"

    @property
    def idle_file(self) -> Path:
        """The dump of the server running alone, whose probes the counts leave out."""
        return self.code_folder / "idle.exec"

    @property
    def classes_folder(self) -> Path:
        """The server's class files, copied out of its image."""
        return self.code_folder / "classes"

    @property
    def last_change(self) -> float:
        """The time the newest record was saved, or 0 when there is none."""
        return max((path.stat().st_mtime for path in self.tests_folder.glob("*.json")), default=0.0)

    def has(self, test: JavaTest) -> bool:
        """Check whether a test is already recorded.

        Returns:
            True when its record exists.
        """
        return self._record_path(test).exists()

    def save(self, record: RecordedTest) -> None:
        """Write the record and its RESTCov logs, replacing any older ones."""
        self.tests_folder.mkdir(parents=True, exist_ok=True)
        RestCovLogFolder(self.logs_of(record.test)).write(record.exchanges)
        JsonCheckpoint.write(self._record_path(record.test), record.to_dict())

    def records(self) -> list[RecordedTest]:
        """Read every record in the folder.

        Returns:
            The records, sorted by test.

        Raises:
            ValueError: If a file is not a test record, naming the file.
        """
        records = []
        for path in sorted(self.tests_folder.glob("*.json")):
            try:
                records.append(RecordedTest.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (KeyError, ValueError, TypeError) as error:
                raise ValueError(f"{path}: not a test record: {error}") from error
        return sorted(records, key=lambda record: record.test)

    def require_finished(self) -> None:
        """Refuse a recording whose run stopped early.

        Raises:
            ValueError: If recording stopped before all tests ran.
        """
        meta = self.meta() if self.has_meta else {}
        saved = sum(1 for _ in self.tests_folder.glob("*.json"))
        if not meta.get("finished") and ("started" in meta or saved < meta.get("tests", 0)):
            raise ValueError(f"Recording did not finish. Resume record in {self.folder}")

    def records_for_coverage(self, *, report: bool = False) -> list[RecordedTest]:
        """Leave out tests for which the framework gave no verdict.

        Returns:
            The eligible records, sorted by test.

        """
        records = self.records()
        self.require_finished()
        if report and (lost := [r for r in records if r.outcome is Outcome.ERROR]):
            requests = sum(r.requests for r in lost)
            print(f"Coverage left out traffic without a verdict (tests {len(lost)}, requests {requests})")
        return [r for r in records if r.outcome is not Outcome.ERROR]

    def failures(self) -> dict[JavaTest, Failure]:
        """Read why each red test failed from the report of its run, in the `testng` folder.

        Returns:
            The failure per red test. A red test without a readable report is left out.
        """
        found = {}
        for record in self.records():
            if record.outcome is not Outcome.PASSED:
                failure = FailureReports.failure(self.folder / "testng" / record.test.id, record.test)
                if failure is not None:
                    found[record.test] = failure
        return found

    def logs_of(self, test: JavaTest) -> Path:
        """Find the RESTCov log folder of one test.

        Returns:
            The folder path.
        """
        return self.logs_folder / test.id

    def gather_logs(self, tests: Iterable[JavaTest], target: Path) -> Path:
        """Copy the log folders of some tests into one folder, so RESTCov measures them together.

        Returns:
            The target folder.
        """
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        for test in tests:
            shutil.copytree(self.logs_of(test), target / test.id)
        return target

    def write_meta(self, meta: dict[str, Any]) -> None:
        """Store facts about the run next to the records, such as the suite and the image."""
        self.folder.mkdir(parents=True, exist_ok=True)
        JsonCheckpoint.write(self.folder / "meta.json", meta, indent=2)

    @property
    def has_meta(self) -> bool:
        """Whether a run already wrote its facts here."""
        return (self.folder / "meta.json").exists()

    def check_memory(self, limits: dict[str, int]) -> None:
        """Compare limits before replacing a recording's project.

        Raises:
            ValueError: If a limit changed, was added or was removed.
        """
        if self.has_meta:
            if self.meta().get("memory_limits", {}) != limits:
                raise ValueError(f"{self.folder} was recorded with other memory_limits. Pick a new --out")
        elif limits and any(self.tests_folder.glob("*.json")):
            raise ValueError(f"{self.folder} holds tests with unknown memory limits. Pick a new --out")

    def check_resume(self, meta: dict[str, Any], tests: list[JavaTest]) -> None:
        """Make sure a run that goes on in this folder records the same suite as before.

        The `RUN_FACTS` are left out, since every run writes its own, and a merge round gets them from the recording.

        Raises:
            ValueError: If a stored fact differs from the new one, or a recorded test is no longer in the suite.
        """
        if self.has_meta:
            stored = self.meta()
            facts = {key for key in meta if key not in self.RUN_FACTS | self.SWITCHES and stored.get(key) != meta[key]}
            if stored.get("memory_limits") != meta.get("memory_limits"):
                facts.add("memory_limits")
            switches = {key for key in self.SWITCHES if bool(stored.get(key)) != bool(meta.get(key))}
            changed = sorted(facts | switches)
            if changed:
                raise ValueError(f"{self.folder} was recorded with another {', '.join(changed)}. Pick a new --out")
        gone = sorted({path.stem for path in self.tests_folder.glob("*.json")} - {test.id for test in tests})
        if gone:
            raise ValueError(f"{self.folder} holds tests the suite no longer has: {', '.join(gone)}")

    def pending(self, tests: list[JavaTest], reset: ResetPolicy) -> set[JavaTest]:
        """Include any earlier tests the policy needs to replay.

        Returns:
            The tests that still need to run.
        """
        recorded = {record.test for record in self.records() if record.outcome is not Outcome.ERROR}
        return (set(tests) - recorded) | reset.redo(recorded, tests)

    def complete(self, tests: list[JavaTest], code: ServerCoverage) -> bool:
        """Check the coverage evidence once no test needs to run.

        Returns:
            False if the service still needs to run alone.

        Raises:
            FileNotFoundError: If a saved test lacks its coverage dump.
        """
        if code.on:
            for test in tests:
                if not self.exec_of(test).is_file():
                    raise FileNotFoundError(f"No code coverage dump for {test.id}")
            if code.needs_idle and not self.idle_file.is_file():
                return False
        return True

    def skipped(self) -> list[JavaTest]:
        """List the recorded tests that TestNG or JUnit skipped.

        Returns:
            The tests, sorted.
        """
        return sorted(record.test for record in self.records() if record.outcome is Outcome.SKIPPED)

    def meta(self) -> dict[str, Any]:
        """Read the facts stored by `write_meta`.

        Returns:
            The stored facts.
        """
        return json.loads((self.folder / "meta.json").read_text(encoding="utf-8"))

    def _record_path(self, test: JavaTest) -> Path:
        return self.tests_folder / f"{test.id}.json"
