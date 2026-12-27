"""The Boundary values step: tries a new value for every candidate and keeps the ones the tests accept."""

import random
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.parameter_constraints import ApiLimits
from lesstests.api_traffic.request_response import Exchange, HttpResponse
from lesstests.boundary.candidates import Candidate, CandidateFinder, Candidates
from lesstests.boundary.runs import PlanRun, PlanRuns, RunStore
from lesstests.boundary.values import Edge
from lesstests.faults.fault_discovery import JsonDocument
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import Outcome
from lesstests.wire.plan import Place, WirePlan
from lesstests.wire.rewrite import RequestValues, WireText

KEPT = "kept"
REFUSED = "refused"
SAME_VALUE = "same value"
NOT_APPLIED = "not applied"


@dataclass(frozen=True, slots=True)
class BoundaryOptions:
    """How the step picks and tries its values.

    Without a `seed` every candidate gets its edges. With one it gets a single random valid value. `two_way` lets
    the proxy translate back. `final_runs` is how often the whole reduced suite runs with all kept values in place.
    """

    seed: int | None = None
    two_way: bool = False
    final_runs: int = 3
    list_items: int | None = None

    @property
    def arm(self) -> str:
        """The name of the arm in reports, like `Boundary, two way`."""
        name = "Boundary" if self.seed is None else f"Random values, seed {self.seed}"
        return f"{name}, two way" if self.two_way else name


@dataclass(slots=True)
class Trial:
    """One value tried for one candidate, and what the test and the service did with it.

    `echo` is empty when the recorded answer does not show the test's own value coming back. Otherwise it says
    whether the new value came back `exact` or `not exact`.
    """

    candidate: Candidate
    limit: str
    value: Any
    verdict: str = SAME_VALUE
    reason: str = ""
    recorded_status: int | None = None
    status: int | None = None
    echo: str = ""
    wall: float = 0.0
    run: PlanRun | None = None

    @property
    def finding(self) -> str:
        """What the service did wrong with a value the description allows, empty for nothing."""
        if self.status is None or self.recorded_status is None or self.verdict in (SAME_VALUE, NOT_APPLIED):
            return ""
        if self.status >= 500 > self.recorded_status:
            return "server error on a valid value"
        if self.recorded_status < 300 and 400 <= self.status < 500:
            return "valid value not found" if self.status == 404 else "valid value refused"
        return "echo not exact" if self.echo == "not exact" and self.status < 300 else ""

    def to_dict(self) -> dict[str, Any]:
        """Turn the trial into JSON friendly data.

        Returns:
            The trial as a dict.
        """
        candidate = self.candidate
        return {
            "candidate": candidate.id,
            "test": candidate.test,
            "position": candidate.position,
            "operation": candidate.operation,
            "place": candidate.place.to_dict(),
            "kind": candidate.domain.kind.value,
            "own": candidate.own,
            "limit": self.limit,
            "value": self.value,
            "verdict": self.verdict,
            "reason": self.reason,
            "recorded_status": self.recorded_status,
            "status": self.status,
            "echo": self.echo,
            "finding": self.finding,
            "wall": round(self.wall, 3),
        }


class KeepRule:
    """Judges one trial run against the recording: a value stays when the test has the outcome it had in Record."""

    RED = "test went red"
    STATUS_CLASS = "service answered another status class"
    ECHO = "echo not exact"

    def __init__(self, record: RecordedTest, two_way: bool) -> None:
        """Keep the recorded run of the test."""
        self._record = record
        self._two_way = two_way

    def judge(self, trial: Trial, run: PlanRun) -> None:
        """Fill in the verdict of a trial, with the reason when the value is refused."""
        position = trial.candidate.position
        recorded = self._record.exchanges[position]
        upstream = run.upstream(position)
        trial.run = run
        trial.wall = run.wall
        trial.recorded_status = recorded.response.status
        trial.status = upstream.status if upstream is not None else None
        trial.echo = self._echo(recorded, trial.candidate, upstream, trial.value)
        if not run.applied:
            trial.verdict = NOT_APPLIED
        elif run.outcome is self._record.outcome:
            trial.verdict = KEPT
        else:
            trial.verdict = REFUSED
            trial.reason = self.RED
            if trial.status is None or trial.status // 100 != trial.recorded_status // 100:
                trial.reason = self.STATUS_CLASS
            elif self._two_way and trial.echo == "not exact":
                trial.reason = self.ECHO

    @staticmethod
    def _leaves(exchange: Exchange) -> dict[tuple[str | int, ...], str]:
        document = JsonDocument.read(exchange)
        return {
            item.path: WireText.of(item.value)
            for item in (document.locations if document else [])
            if not isinstance(item.value, (dict, list)) and item.value is not None
        }

    @classmethod
    def _echo(cls, recorded: Exchange, candidate: Candidate, upstream: HttpResponse | None, value: Any) -> str:
        """Compare the places where the recorded JSON answer holds the own value with the new answer.

        The answer field at the path of the candidate decides, else the fields with its name. Without such a
        field any place may hold the new value, and an answer that kept the own value everywhere proves nothing.

        Returns:
            `exact`, `not exact`, or nothing when the recording does not show the value coming back.
        """
        own, sent = WireText.of(candidate.own), WireText.of(value)
        places = [path for path, text in cls._leaves(recorded).items() if text == own]
        answer = cls._leaves(Exchange(recorded.request, upstream)) if upstream is not None else {}
        same = [path for path in places if path == candidate.place.path]
        mirror = same or [path for path in places if candidate.place.name in path[-1:]]
        if mirror:
            return "exact" if all(answer.get(path) == sent for path in mirror) else "not exact"
        if not places or all(answer.get(path) == own for path in places):
            return ""
        return "exact" if any(answer.get(path) == sent for path in places) else "not exact"


@dataclass(slots=True)
class BoundaryResult:
    """What a run of the step found: every trial, and the final runs of the reduced suite per test."""

    trials: list[Trial]
    plans: dict[str, WirePlan]
    finals: dict[str, list[PlanRun]] = field(default_factory=dict)
    made: int = 0

    def unsafe(self, records: dict[str, RecordedTest]) -> dict[str, str]:
        """List the kept tests whose final runs differ from Record.

        Returns:
            What differs per test: the outcome, the answer statuses, or a run that was not applied.
        """
        found: dict[str, str] = {}
        for test, runs in self.finals.items():
            record = records[test]
            statuses = [exchange.response.status for exchange in record.exchanges]
            if any(run.outcome is not record.outcome for run in runs):
                found[test] = "outcome"
            elif any(run.statuses != statuses for run in runs):
                found[test] = "answer statuses"
            elif not all(run.applied for run in runs):
                found[test] = "not applied"
        return found


class BoundaryStudy:
    """Tries values on the candidates of the kept tests, then runs the reduced suite with every kept value.

    Each run is one test alone after a reset. A candidate keeps the first of its values that passes the keep rule.
    """

    def __init__(self, recording: Recording, kept: list[str], options: BoundaryOptions) -> None:
        """Find the candidates of the kept tests that passed in Record, and plan the values to try.

        Raises:
            ValueError: If the list is empty, a test is missing or the recording did not reset per test.
        """
        meta = recording.meta()
        if not kept:
            raise ValueError("The kept list is empty")
        if meta.get("reset"):
            raise ValueError(f"boundary needs a recording that reset before every test, this one reset {meta['reset']}")
        spec = Path(meta["spec"])
        self.recording = recording
        self.options = options
        self.records = {record.test.id: record for record in recording.records()}
        unknown = sorted(set(kept) - set(self.records))
        if unknown:
            raise ValueError(f"{recording.folder} holds no test {', '.join(unknown)}")
        self.kept = list(dict.fromkeys(kept))
        passing = [self.records[test] for test in self.kept if self._passed(self.records[test])]
        api = ApiDescription.load(spec, meta.get("restcov_base_path"))
        self.candidates: Candidates = CandidateFinder(api, ApiLimits.load(spec), options.list_items).find(passing)
        self._api = api
        self.skipped: dict[str, str] = {}
        self.trials = [
            Trial(candidate, edge.limit, edge.value)
            for candidate in self.candidates.found
            for edge in self._values(candidate)
        ]

    @staticmethod
    def _passed(record: RecordedTest) -> bool:
        return record.outcome is Outcome.PASSED and not record.errors

    def _values(self, candidate: Candidate) -> list[Edge]:
        """Pick the values to try for one candidate: its edges, or one random valid value.

        Returns:
            The values. The seed and the candidate together fix a random value, whatever the order of the run.
        """
        path = candidate.place.location == Place.PATH
        domain = candidate.domain.for_path() if path else candidate.domain
        if not domain.documented or domain.limits.skip or not domain.limits.kind:
            self.skipped[candidate.id] = domain.limits.skip or "no declared scalar type"
            return []
        if self.options.seed is None:
            edges = domain.edges()
            if (domain.limits.longest or 0) > domain.MAX_LENGTH or any(
                isinstance(v, str) and len(v) > domain.MAX_LENGTH for v in domain.limits.listed
            ):
                self.skipped[candidate.id] = f"text exceeds {domain.MAX_LENGTH} characters"
        else:
            rng = random.Random(f"{self.options.seed}:{candidate.id}")
            value = domain.random(rng)
            edges = [] if value is None else [Edge("random", value)]
        if not edges:
            self.skipped.setdefault(candidate.id, "no representable value satisfies the limits")
        if path:
            request = self.records[candidate.test].exchanges[candidate.position].request
            values = RequestValues.of(request, self._api)
            safe = []
            for edge in edges:
                changed = values.replace(candidate.place, edge.value)
                if (
                    edge.value in ("", ".", "..")
                    or changed is None
                    or self._api.match(request.method, changed.target) != values.operation
                ):
                    self.skipped[candidate.id] = "value would change the route"
                else:
                    safe.append(edge)
            return safe
        return edges

    def _pending(self) -> list[Trial]:
        """Leave out the values that equal the test's own, since they change nothing.

        Returns:
            The trials that need a run.
        """
        return [
            trial
            for trial in self.trials
            if WireText.of(trial.value) != WireText.of(trial.candidate.own)
            or (trial.candidate.place.location == Place.BODY and type(trial.value) is not type(trial.candidate.own))
        ]

    def budget(self, store: RunStore) -> dict[str, Any]:
        """Count the runs the step needs and estimate their time from the time Record took per test.

        Returns:
            The counts and the estimate in seconds, None when the recording has no times.
        """
        two_way = self.options.two_way
        pending = self._pending()
        stored = sum(
            store.path(trial.candidate.test, trial.candidate.plan(trial.value, two_way), 0).exists()
            for trial in pending
        )
        meta = self.recording.meta()
        per_run = None
        if meta.get("started") and meta.get("finished") and meta.get("tests"):
            span = datetime.fromisoformat(meta["finished"]) - datetime.fromisoformat(meta["started"])
            per_run = span.total_seconds() / meta["tests"]
        finals = len(self.kept) * self.options.final_runs
        runs = len(pending) - stored + finals
        return {
            "kept_tests": len(self.kept),
            "candidates": len(self.candidates.found),
            "values_to_try": len(pending),
            "trial_runs_in_store": stored,
            "final_runs_at_most": finals,
            "seconds_per_run": per_run,
            "estimated_seconds_at_most": None if per_run is None else round(runs * per_run),
        }

    def run(self, runs: PlanRuns) -> BoundaryResult:
        """Try every value, then run each kept test with all its kept values in place.

        Returns:
            The trials and the final runs.
        """
        two_way = self.options.two_way
        for trial in self._pending():
            candidate = trial.candidate
            run = runs.get(candidate.test, candidate.plan(trial.value, two_way))
            KeepRule(self.records[candidate.test], two_way).judge(trial, run)
        chosen: dict[Candidate, Trial] = {}
        for trial in self.trials:
            if trial.verdict == KEPT:
                chosen.setdefault(trial.candidate, trial)
        plans = {
            test: WirePlan(
                tuple(trial.candidate.edit(trial.value) for trial in chosen.values() if trial.candidate.test == test),
                two_way,
            )
            for test in self.kept
        }
        result = BoundaryResult(self.trials, plans)
        for test, plan in plans.items():
            result.finals[test] = [runs.get(test, plan, index) for index in range(1, self.options.final_runs + 1)]
        result.made = runs.made
        return result
