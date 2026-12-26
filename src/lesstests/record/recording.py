"""The Record step: every test runs alone and its exchanges land in a recording folder."""

import json
import shutil
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar, Protocol, Self

from lesstests.checkpoint import JsonCheckpoint
from lesstests.coverage.failures import Failure, FailureReports
from lesstests.coverage.jacoco import NoServerCoverage, ServerCoverage
from lesstests.http.exchange import Exchange
from lesstests.privacy import message, write_private
from lesstests.record.proxy import Proxy
from lesstests.subject.java import JavaTest, JvmRunner, Outcome, SuiteFinder
from lesstests.subject.service import Service


@dataclass(slots=True)
class RecordedTest:
    """What one test did when it ran alone: its outcome and every exchange it caused."""

    test: JavaTest
    outcome: Outcome
    seconds: float
    exchanges: list[Exchange] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def requests(self) -> int:
        """The number of requests that reached the service."""
        return len(self.exchanges)

    def to_dict(self) -> dict[str, Any]:
        """Turn the record into JSON friendly data.

        Returns:
            The record as a dict.
        """
        return {
            "test": self.test.id,
            "outcome": self.outcome.value,
            "seconds": round(self.seconds, 3),
            "exchanges": [exchange.to_dict() for exchange in self.exchanges],
            "errors": self.errors,
            **({"reason": self.reason} if self.reason else {}),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a record saved by `to_dict`.

        Returns:
            The record.

        Raises:
            ValueError: If an exchange is broken, naming its index.
        """
        exchanges = []
        for index, exchange in enumerate(raw["exchanges"]):
            try:
                exchanges.append(Exchange.from_dict(exchange))
            except ValueError as error:
                raise ValueError(f"exchange {index}: {error}") from error
        return cls(
            JavaTest.from_id(raw["test"]),
            Outcome(raw["outcome"]),
            raw["seconds"],
            exchanges,
            list(raw["errors"]),
            raw.get("reason", ""),
        )


class RestCovLogFolder:
    """A folder of numbered `-request.txt` and `-response.txt` files, the log format RESTCov reads."""

    def __init__(self, folder: Path) -> None:
        """Point at the folder, which may not exist yet."""
        self.folder = folder

    def write(self, exchanges: Iterable[Exchange]) -> Path:
        """Write the exchanges, replacing whatever the folder held.

        Returns:
            The folder.
        """
        if self.folder.exists():
            shutil.rmtree(self.folder)
        self.folder.mkdir(parents=True)
        for number, exchange in enumerate(exchanges, start=1):
            write_private(self.folder / f"{number}-request.txt", exchange.request.to_restcov_text())
            write_private(self.folder / f"{number}-response.txt", exchange.response.to_restcov_text())
        return self.folder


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

    def records_for_coverage(self, *, report: bool = False) -> list[RecordedTest]:
        """Leave out tests for which the framework gave no verdict.

        Returns:
            The eligible records, sorted by test.

        Raises:
            ValueError: If recording stopped before all tests ran.
        """
        records = self.records()
        meta = self.meta() if self.has_meta else {}
        if not meta.get("finished") and ("started" in meta or len(records) < meta.get("tests", 0)):
            raise ValueError(f"Recording did not finish. Resume record in {self.folder}")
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

    def pending(self, tests: list[JavaTest], reset: "ResetPolicy") -> set[JavaTest]:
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


class ResetPolicy(Protocol):
    """Says before which tests the recorder resets the service."""

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Decide whether the service gets reset before `test`. `previous` is the test this run recorded last.

        Returns:
            True for a reset.
        """
        ...

    def facts(self) -> dict[str, str]:
        """Name the policy for the recording's facts, so a resumed run can't mix two policies.

        Returns:
            The facts, empty for the default, so older recordings still resume.
        """
        ...

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Pick the recorded tests a resumed run has to record again, so they see the same data as before.

        Returns:
            The tests to record again.
        """
        ...

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Take in the traffic the proxy saw, for a policy that resets only after some kinds of requests."""
        ...

    def again(self, record: RecordedTest) -> bool:
        """Decide whether a test that just ran gets a reset and a second run, which replaces its record.

        Returns:
            True for a reset and a second run.
        """
        ...


class EveryTest:
    """Reset before every test, so each one starts from the same data."""

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Always reset.

        Returns:
            True.
        """
        return True

    def facts(self) -> dict[str, str]:
        """The default, so nothing to store.

        Returns:
            No facts.
        """
        return {}

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Nothing, since every test starts from a reset anyway.

        Returns:
            No tests.
        """
        return set()

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Ignore the traffic, since the next test gets a reset anyway."""

    def again(self, record: RecordedTest) -> bool:
        """Never run a test twice.

        Returns:
            False.
        """
        return False


class EveryClass:
    """Reset before the first test of each class, for a service whose reset takes too long to do per test.

    The tests of one class still run alone, each in its own JVM, but they see what the earlier ones left behind.
    """

    NAME: ClassVar[str] = "every class"

    def due(self, previous: JavaTest | None, test: JavaTest) -> bool:
        """Reset when the class changes, and before the first test of a run.

        Returns:
            True for a reset.
        """
        return previous is None or previous.class_name != test.class_name

    def facts(self) -> dict[str, str]:
        """Store the policy.

        Returns:
            The facts.
        """
        return {"reset": self.NAME}

    def redo(self, recorded: set[JavaTest], tests: list[JavaTest]) -> set[JavaTest]:
        """Every recorded test of a class that a stopped run left half done.

        Its remaining tests would start from a reset, without what the earlier ones left behind.

        Returns:
            The tests to record again.
        """
        unfinished = {test.class_name for test in tests if test not in recorded}
        return {test for test in recorded if test.class_name in unfinished}

    def observe(self, exchanges: list[Exchange], errors: list[str]) -> None:
        """Ignore the traffic, since only the class decides."""

    def again(self, record: RecordedTest) -> bool:
        """Never run a test twice.

        Returns:
            False.
        """
        return False


@dataclass(frozen=True, slots=True)
class ResetTime:
    """One reset of the service, the test it came before and how long it took."""

    before: JavaTest
    seconds: float


class Recorder:
    """The Record step. Runs every test alone, with the proxy writing down each exchange.

    The reset policy says before which tests the service gets reset.
    """

    def __init__(
        self,
        suite: SuiteFinder,
        runner: JvmRunner,
        service: Service,
        proxy: Proxy,
        recording: Recording,
        reset: ResetPolicy | None = None,
        code: ServerCoverage | None = None,
        redo_skipped: int = 0,
        verify: Callable[[], None] | None = None,
    ) -> None:
        """Wire the parts together. The default policy resets before every test, and the server runs without JaCoCo.

        A test that comes back skipped is reset and run again, at most `redo_skipped` more times.
        `verify` checks each attempt after capture and before any retry or save.
        """
        self._verify = verify
        self._redo_skipped = redo_skipped
        self._suite = suite
        self._runner = runner
        self._service = service
        self._proxy = proxy
        self._recording = recording
        self._reset = reset or EveryTest()
        self._code = code or NoServerCoverage()
        self.resets: list[ResetTime] = []
        self.repeats: list[RecordedTest] = []

    def run(
        self,
        meta: dict[str, Any],
        progress: Callable[[int, int, RecordedTest], None] | None = None,
        tests: list[JavaTest] | None = None,
    ) -> None:
        """Record every test that has no record yet, so an interrupted run picks up where it stopped.

        `tests` limits the run to some tests, such as the merged copies of one merge round.
        A missing verdict gets one more attempt under the same reset policy.

        Raises:
            RuntimeError: If three consecutive tests have no verdict after retrying.
        """
        # The suite's order stays, since JUnit's order keeps @Order and the tests of a class together.
        tests = list(self._suite.tests() if tests is None else tests)
        meta = {**meta, **self._reset.facts(), **self._code.facts()}
        if self._redo_skipped:
            meta["redo_skipped"] = self._redo_skipped
        self._recording.check_resume(meta, tests)
        started = datetime.now(UTC).isoformat(timespec="seconds")
        stored = self._recording.meta() if self._recording.has_meta else {}
        started = stored.get("started", started)
        pending = self._recording.pending(tests, self._reset)
        if not pending and self._recording.complete(tests, self._code):
            if not stored.get("finished"):
                self._recording.write_meta(
                    {
                        **meta,
                        "tests": len(tests),
                        "started": started,
                        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
                    }
                )
            return
        self._recording.write_meta({**meta, "tests": len(tests), "started": started})
        missing: list[str] = []
        consecutive = 0
        with self._proxy:
            try:
                self._service.start()
                self._code_after_start()
                previous: JavaTest | None = None
                for number, test in enumerate(tests, start=1):
                    if test not in pending:
                        continue
                    record = self._record_one(test, self._reset.due(previous, test))
                    previous = test
                    self._recording.save(record)
                    if progress is not None:
                        progress(number, len(tests), record)
                    if record.outcome is Outcome.ERROR:
                        missing.append(test.id)
                        consecutive += 1
                        if consecutive == 3:
                            raise RuntimeError(
                                f"3 consecutive tests without a verdict. Check the JVM for {', '.join(missing[-3:])}"
                            )
                    else:
                        consecutive = 0
            finally:
                self._service.stop()
        if missing:
            print(f"Tests without a verdict ({len(missing)})", *missing, sep="\n  ", flush=True)
        finished = datetime.now(UTC).isoformat(timespec="seconds")
        self._recording.write_meta({**meta, "tests": len(tests), "started": started, "finished": finished})

    def _code_after_start(self) -> None:
        """Dump what the server covers on its own, unless an earlier run got that far.

        Its startup never reaches a test, since every policy resets before the first test of a run.
        """
        if not self._recording.idle_file.exists():
            self._code.idle(self._recording.idle_file)

    def _record_one(self, test: JavaTest, reset: bool) -> RecordedTest:
        record = self._attempt(test, reset)
        for attempt in range(1, self._redo_skipped + 1):
            if record.outcome is not Outcome.SKIPPED:
                break
            name = message(test.id)
            print(f"Redo {attempt} of {self._redo_skipped}: {name} was skipped, so it runs again", flush=True)
            record = self._attempt(test, True)
        return record

    def _attempt(self, test: JavaTest, reset: bool) -> RecordedTest:
        if reset:
            self._reset_service(test)
        record = self._run_one(test)
        if record.outcome is not Outcome.ERROR and self._reset.again(record):
            self.repeats.append(record)
            self._reset_service(test)
            record = self._run_one(test)
        if record.outcome is Outcome.ERROR:
            self.repeats.append(record)
            if self._reset.due(test, test):
                self._reset_service(test)
            record = self._run_one(test)
        return record

    def _reset_service(self, test: JavaTest) -> None:
        started = time.monotonic()
        self._service.reset()
        self.resets.append(ResetTime(test, time.monotonic() - started))
        self._code.clear()

    def _run_one(self, test: JavaTest) -> RecordedTest:
        """Capture a single attempt.

        Returns:
            The outcome, traffic and any reason for a missing verdict.
        """
        # A late answer from the previous test must not end up in this one, but the policy still sees it.
        self._reset.observe(*self._proxy.log.take())
        result = self._runner.run(test)
        exchanges, errors = self._proxy.log.take()
        self._reset.observe(exchanges, errors)

        # The dump comes before the record is saved, so a saved record always has its dump.
        self._code.dump(self._recording.exec_of(test))
        if self._verify is not None:
            self._verify()
        reason = ""
        if result.outcome is Outcome.ERROR:
            reason = "JVM timed out" if result.exit_code is None else f"JVM exit code {result.exit_code}"
        return RecordedTest(test, result.outcome, result.seconds, exchanges, errors, reason)
