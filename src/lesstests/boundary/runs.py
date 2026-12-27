"""Runs one test alone under a plan, and keeps every such run in a folder so it is made only once."""

import hashlib
import json
import time
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.request_response import Exchange, HttpResponse
from lesstests.privacy import write_private
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, JvmRunner, Outcome
from lesstests.subject.subjects import SUBJECTS, Connection, Runners, SuiteCatalog
from lesstests.wire.plan import WirePlan
from lesstests.wire.session import WireSession


@dataclass(slots=True)
class PlanRun:
    """What one test did when it ran alone under a plan: its outcome, its traffic and the log of the proxy.

    `seconds` is the time of the test JVM. `wall` also holds the reset before it. `console` is the end of the
    console output of a test that did not pass.
    """

    test: str
    plan: WirePlan
    index: int
    outcome: Outcome
    seconds: float
    wall: float
    exchanges: list[Exchange] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    wire: dict[str, Any] = field(default_factory=dict)
    console: str = ""

    @property
    def statuses(self) -> list[int]:
        """The status of every answer, in order."""
        return [exchange.response.status for exchange in self.exchanges]

    @property
    def applied(self) -> bool:
        """Whether every planned edit found its request and the proxy reached the service each time."""
        return not self.errors and not self.wire.get("missed")

    def upstream(self, position: int) -> HttpResponse | None:
        """Find the answer the service gave to the request at one place, before any translation.

        Returns:
            The answer, or None when the test sent no such request.
        """
        for row in self.wire.get("changed", []):
            if row["position"] == position and "upstream" in row:
                return HttpResponse.from_dict(row["upstream"])
        return self.exchanges[position].response if position < len(self.exchanges) else None

    def to_dict(self) -> dict[str, Any]:
        """Turn the run into JSON friendly data.

        Returns:
            The run as a dict.
        """
        return {
            "test": self.test,
            "plan": self.plan.to_dict(),
            "index": self.index,
            "outcome": self.outcome.value,
            "seconds": round(self.seconds, 3),
            "wall": round(self.wall, 3),
            "exchanges": [exchange.to_dict() for exchange in self.exchanges],
            "errors": self.errors,
            "wire": self.wire,
            "console": self.console,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a run saved by `to_dict`.

        Returns:
            The run.
        """
        return cls(
            raw["test"],
            WirePlan.from_dict(raw["plan"]),
            raw["index"],
            Outcome(raw["outcome"]),
            raw["seconds"],
            raw["wall"],
            [Exchange.from_dict(exchange) for exchange in raw["exchanges"]],
            list(raw["errors"]),
            raw["wire"],
            raw.get("console", ""),
        )


class RunStore:
    """A folder of plan runs, one file per test, plan and run number."""

    def __init__(self, folder: Path) -> None:
        """Point at the folder, which may not exist yet."""
        self.folder = folder
        self._identity = ""

    @classmethod
    def for_recording(cls, folder: Path, recording: Recording) -> Self:
        """Check that the stored runs belong to this recording and description.

        Returns:
            A store that writes its identity on the first save.

        Raises:
            ValueError: If the store belongs to another recording or has no identity.
        """
        store = cls(folder)
        digest = hashlib.sha256()
        paths = [recording.folder / "meta.json", Path(recording.meta()["spec"])]
        for path in [*paths, *sorted(recording.tests_folder.glob("*.json"))]:
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
        store._identity = digest.hexdigest()
        marker = folder / "recording.sha256"
        if marker.exists():
            if marker.read_text() != store._identity:
                raise ValueError("The boundary store belongs to a different recording or API description")
        elif folder.exists() and any(folder.iterdir()):
            raise ValueError("The boundary store has no recording identity. Use an empty folder")
        return store

    def path(self, test: str, plan: WirePlan, index: int) -> Path:
        """Name the file of one run.

        Returns:
            The path.

        Raises:
            ValueError: If the test id is not a folder name.
        """
        if not test or Path(test).name != test or test == "..":
            raise ValueError("The test id must be a single folder name")
        return self.folder / test / f"{plan.key}-{index}.json"

    def load(self, test: str, plan: WirePlan, index: int) -> PlanRun | None:
        """Read a run that was made before.

        Returns:
            The run, or None when the store does not hold it.
        """
        path = self.path(test, plan, index)
        return PlanRun.from_dict(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None

    def save(self, run: PlanRun) -> None:
        """Write one run. The file appears whole or not at all, so a stopped job leaves no half run."""
        path = self.path(run.test, run.plan, run.index)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self._identity:
            write_private(self.folder / "recording.sha256", self._identity)
        if run.errors or run.outcome is Outcome.ERROR:
            return
        temporary = path.with_suffix(".tmp")
        write_private(temporary, json.dumps(run.to_dict(), indent=1))
        temporary.replace(path)


class PlanRunner(Protocol):
    """Runs one test alone under a plan."""

    def run(self, test: str, plan: WirePlan, index: int) -> PlanRun:
        """Run the test with the plan armed at the proxy.

        Returns:
            The run.
        """
        ...


@dataclass(slots=True)
class BoundarySession:
    """One running service and its proxy, for tests that run alone after a reset, as in Record."""

    CONSOLE_TAIL = 3000

    connection: Connection
    runner: JvmRunner
    api: ApiDescription
    reports: Path

    @classmethod
    @contextmanager
    def open(cls, recording: Recording, output: Path, env: dict[str, str]) -> Generator[Self, None, None]:
        """Start the service and the proxy. The tests run from the compiled copy of the recording.

        Yields:
            The session, with the service up.

        Raises:
            ValueError: If Record did not reset before every test.
        """
        meta = recording.meta()
        if meta.get("reset"):
            # Such a test ran on data an earlier test of its class left behind. Alone after a reset it can go red
            # under any plan, and the value would get the blame.
            raise ValueError(f"boundary needs a recording that reset before every test, this one reset {meta['reset']}")
        if meta["subject"] not in SUBJECTS or meta["subject"] == "google-drive":
            raise ValueError("boundary needs a local service that can reset before every test")
        subject = SuiteCatalog.recorded(meta)
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        connection = subject.connect(env)
        project = subject.toolchain.project(Path(meta["project"]), recording.project_folder, ())
        reports = output / "reports"
        runner = Runners.of(subject, project, reports, connection.settings)
        with connection.proxy:
            try:
                connection.service.start()
                yield cls(connection, runner, api, reports)
            finally:
                connection.service.stop()

    def run(self, test: str, plan: WirePlan, index: int) -> PlanRun:
        """Reset the service and run one test alone with the plan armed at the proxy.

        Returns:
            The run.
        """
        started = time.monotonic()
        proxy = self.connection.proxy
        self.connection.service.reset()
        session = WireSession(plan, self.api)

        # A late answer from the previous test must not end up in this one.
        proxy.log.take()
        proxy.wire(session)
        try:
            result = self.runner.run(JavaTest.from_id(test))
        finally:
            proxy.wire(None)
        exchanges, errors = proxy.log.take()
        console = self.reports / test / "console.log"
        tail = ""
        if result.outcome is not Outcome.PASSED and console.exists():
            tail = console.read_text(encoding="utf-8", errors="replace")[-self.CONSOLE_TAIL :]
        wall = time.monotonic() - started
        return PlanRun(test, plan, index, result.outcome, result.seconds, wall, exchanges, errors, session.log(), tail)


class PlanRuns:
    """Hands out plan runs: from the store when the run was made before, otherwise from a live session.

    The service starts at the first run the store does not hold, so a job that only reads starts nothing.
    """

    def __init__(self, store: RunStore, connect: Callable[[], AbstractContextManager[PlanRunner]]) -> None:
        """Keep the store and the way to open a session."""
        self._store = store
        self._connect = connect
        self._stack = ExitStack()
        self._session: PlanRunner | None = None
        self.made = 0

    def get(self, test: str, plan: WirePlan, index: int = 0) -> PlanRun:
        """Find or make the run of a test under a plan. `index` tells repeats of the same plan apart.

        Returns:
            The run.
        """
        run = self._store.load(test, plan, index)
        if run is None:
            if self._session is None:
                self._session = self._stack.enter_context(self._connect())
            run = self._session.run(test, plan, index)
            self._store.save(run)
            self.made += 1
        return run

    def __enter__(self) -> Self:
        """Start without a session.

        Returns:
            The runs.
        """
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        """Stop the service when a session was opened."""
        self._stack.close()
