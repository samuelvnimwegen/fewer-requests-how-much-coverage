"""The Record step: every test runs alone and its exchanges land in a recording folder."""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from lesstests.coverage.jacoco import NoServerCoverage, ServerCoverage
from lesstests.privacy import message
from lesstests.record.proxy import Proxy
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_reset import EveryTest, ResetPolicy, ResetTime
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, JvmRunner, Outcome, SuiteFinder
from lesstests.subject.service import Service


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
