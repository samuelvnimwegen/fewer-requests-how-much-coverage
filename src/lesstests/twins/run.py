"""Runs each kept test alone with its twins, twice to find the stable ones and then again to check them."""

import json
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self

from lesstests.http.api import ApiDescription
from lesstests.http.exchange import Exchange
from lesstests.record.proxy import Proxy
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import JavaTest, JvmRunner
from lesstests.subject.service import Service
from lesstests.subject.subjects import SUBJECTS, Runners
from lesstests.twins.plan import Twin, TwinPlan
from lesstests.wire.plan import WirePlan
from lesstests.wire.session import WireSession

type Trial = Callable[[str, WirePlan], dict[str, Any]]


class TwinRunner:
    """Runs one test alone after a reset, with the proxy sending the twins of a plan."""

    def __init__(self, service: Service, proxy: Proxy, runner: JvmRunner, api: ApiDescription) -> None:
        """Keep the parts of a live run."""
        self._service = service
        self._proxy = proxy
        self._runner = runner
        self._api = api

    @classmethod
    @contextmanager
    def open(cls, recording: Recording, scratch: Path, env: dict[str, str]) -> Generator[Self, None, None]:
        """Compile a copy of the recorded project, start the service and the proxy, and stop both at the end.

        Yields:
            The runner.
        """
        meta = recording.meta()
        subject = SUBJECTS[meta["subject"]]
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        connection = subject.connect(env)
        with TemporaryDirectory(dir=scratch) as folder:
            project = subject.toolchain.project(recording.project_folder, Path(folder) / "project", ())
            project.prepare()
            runner = Runners.of(subject, project, Path(folder) / "reports", connection.settings)
            with connection.proxy:
                connection.service.start()
                try:
                    yield cls(connection.service, connection.proxy, runner, api)
                finally:
                    connection.service.stop()

    def __call__(self, test: str, plan: WirePlan) -> dict[str, Any]:
        """Run the test once.

        Returns:
            Its outcome, the wall time with the reset, the exchanges the test saw and the log of the plan.
        """
        started = time.monotonic()
        self._service.reset()

        # A late answer from the previous test must not end up in this one.
        self._proxy.log.take()
        session = WireSession(plan, self._api)
        self._proxy.wire(session)
        try:
            result = self._runner.run(JavaTest.from_id(test))
        finally:
            self._proxy.wire(None)
        exchanges, errors = self._proxy.log.take()
        return {
            "test": test,
            "outcome": result.outcome.value,
            "seconds": round(result.seconds, 3),
            "wall": round(time.monotonic() - started, 3),
            "exchanges": [exchange.to_dict() for exchange in exchanges],
            "errors": errors,
            "wire": session.log(),
        }


@dataclass(slots=True)
class Run:
    """One saved run of one test, read back."""

    raw: dict[str, Any]

    def keeps(self, record: RecordedTest) -> bool:
        """Check that the test ended as in Record and saw the same answer statuses.

        Returns:
            True when both are the same.
        """
        statuses = [exchange["response"]["status"] for exchange in self.raw["exchanges"]]
        recorded = [exchange.response.status for exchange in record.exchanges]
        return self.raw["outcome"] == record.outcome.value and statuses == recorded

    def twins(self) -> dict[str, dict[str, Any]]:
        """The twins that were sent, by name.

        Returns:
            The log row of each twin.
        """
        return {row["tag"]: row for row in self.raw["wire"]["extras"]}

    def status(self, name: str) -> int | None:
        """The status the service gave a twin.

        Returns:
            The status, or None when the twin was not sent or got no answer.
        """
        row = self.twins().get(name)
        return row["response"]["status"] if row is not None and "response" in row else None

    def exchange(self, name: str) -> Exchange:
        """The twin with its answer, as an exchange.

        Returns:
            The exchange.
        """
        row = self.twins()[name]
        return Exchange.from_dict({"request": row["request"], "response": row["response"]})


@dataclass(slots=True)
class TwinVerdict:
    """What the runs say about one twin. The verdicts are explained in `docs/twins.md`."""

    test: str
    twin: Twin
    verdict: str
    status: int | None
    checks: list[int | None] = field(default_factory=list)

    @property
    def confirmed(self) -> bool:
        """Whether the twin was stable and every check run gave its expected status again."""
        return self.verdict == "stable" and bool(self.checks) and all(s == self.status for s in self.checks)


class TwinStudy:
    """The runs of one plan. Runs `find-1` and `find-2` send every twin, the check runs only the stable ones.

    Each run of each test lands in its own file, so a stopped study goes on where it stopped.
    """

    FIND = ("find-1", "find-2")

    def __init__(self, plan: TwinPlan, records: list[RecordedTest], folder: Path, checks: int = 3) -> None:
        """Keep the plan, the recorded tests and where the runs go."""
        self.plan = plan
        self.records = {record.test.id: record for record in records}
        self.folder = folder
        self.checks = tuple(f"check-{number}" for number in range(1, checks + 1))

    def execute(self, trial: Trial, progress: Callable[[str, str], None] | None = None) -> list[TwinVerdict]:
        """Run every stage that has not run yet.

        Returns:
            The verdict of every twin.
        """
        for stage in self.FIND:
            for test in self.plan.twins:
                self._run(stage, test, self.plan.wire(test), trial, progress)
        stable = self._stable()
        for stage in self.checks:
            for test, names in stable.items():
                self._run(stage, test, self.plan.wire(test, names), trial, progress)
        return self.verdicts()

    def _run(self, stage: str, test: str, wire: WirePlan, trial: Trial, progress: Callable | None) -> None:
        path = self.folder / stage / f"{test}.json"
        if path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".tmp").write_text(json.dumps(trial(test, wire), indent=1), encoding="utf-8")
        path.with_suffix(".tmp").replace(path)
        if progress is not None:
            progress(stage, test)

    def runs(self, stage: str, test: str) -> Run | None:
        """Read one saved run.

        Returns:
            The run, or None when it did not happen.
        """
        path = self.folder / stage / f"{test}.json"
        return Run(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None

    def _stable(self) -> dict[str, set[str]]:
        found: dict[str, set[str]] = {}
        for verdict in (verdict for verdict in self._find_verdicts() if verdict.verdict == "stable"):
            found.setdefault(verdict.test, set()).add(verdict.twin.name)
        return found

    def _find_verdicts(self) -> list[TwinVerdict]:
        verdicts = []
        for test, twins in self.plan.twins.items():
            runs = [self.runs(stage, test) for stage in self.FIND]
            kept = all(run is not None and run.keeps(self.records[test]) for run in runs)
            for twin in twins:
                statuses = [run.status(twin.name) if run is not None else None for run in runs]
                verdict = "carrier changed" if not kept else "unstable" if statuses[0] != statuses[1] else "stable"
                verdict = "not answered" if kept and None in statuses else verdict
                verdict = "not run" if None in runs else verdict
                verdicts.append(TwinVerdict(test, twin, verdict, statuses[0] if verdict == "stable" else None))
        return verdicts

    def verdicts(self) -> list[TwinVerdict]:
        """Join the two find runs and the check runs into one verdict per twin.

        Returns:
            The verdicts in plan order.
        """
        verdicts = self._find_verdicts()
        for verdict in verdicts:
            if verdict.verdict == "stable":
                runs = [self.runs(stage, verdict.test) for stage in self.checks]
                verdict.checks = [run.status(verdict.twin.name) if run else None for run in runs]
        return verdicts

    def unsafe(self) -> dict[str, list[str]]:
        """Find the tests that did not end as in Record in a check run, with all their stable twins in place.

        Returns:
            The check runs that differed, per test.
        """
        found = {
            test: [
                stage for stage in self.checks if (run := self.runs(stage, test)) and not run.keeps(self.records[test])
            ]
            for test in self._stable()
        }
        return {test: stages for test, stages in found.items() if stages}
