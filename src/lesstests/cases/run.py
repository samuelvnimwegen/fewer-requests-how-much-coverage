"""The cases of a recording, and the cases one recording loses against another."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from lesstests.cases.case import Case, SentRequest
from lesstests.cases.origins import Origins, RunIds
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import Outcome


@dataclass(slots=True)
class RecordingCases:
    """Every case of one recording, with the tests that sent it."""

    by_test: dict[str, set[Case]]
    witness: dict[Case, SentRequest] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)

    @classmethod
    def read(cls, recording: Recording, origins: Callable[[], Origins] = RunIds) -> "RecordingCases":
        """Build the cases of every test with fresh origins, in the order the tests ran.

        The order comes from the `Date` header of each test's first answer, then from the test id.

        Returns:
            The cases.
        """
        records = sorted(recording.records(), key=cls._started)
        rule = origins()
        cases = cls({record.test.id: set() for record in records})
        main = next((ex.request.headers.get("Authorization") for r in records for ex in r.exchanges), None)
        for record in records:
            if record.outcome is not Outcome.PASSED:
                cases.failed.append(record.test.id)
            for number, exchange in enumerate(record.exchanges, 1):
                sent = SentRequest(record.test.id, number, exchange)
                inputs = rule.inputs(sent)

                # Only the role of the caller counts, so a run with other credentials still matches.
                if sent.user != main:
                    inputs.fields.append(("$user", "another user" if sent.user else "no user"))
                case = Case.of(sent, inputs)
                cases.by_test[record.test.id].add(case)
                cases.witness.setdefault(case, sent)
                rule.learn(sent)
        return cases

    @staticmethod
    def _started(record: RecordedTest) -> tuple[datetime, str]:
        """Sort key for run order.

        Returns:
            The time of the first answer, or the earliest time when there is none, then the test id.
        """
        first = SentRequest(record.test.id, 1, record.exchanges[0]).when if record.exchanges else None
        return (first or datetime.min.replace(tzinfo=UTC), record.test.id)

    @property
    def all(self) -> set[Case]:
        """Every distinct case."""
        return set(self.witness)


@dataclass(slots=True)
class LostCases:
    """The cases of an original recording that a new recording never sends."""

    original: RecordingCases
    new: RecordingCases

    @property
    def lost(self) -> list[Case]:
        """The lost cases, sorted by their line."""
        return sorted(self.original.all - self.new.all, key=lambda case: case.line)

    def lines(self) -> list[str]:
        """Write one line per lost case.

        When the new recording sends the same operation, command and status, the line names only the inputs that
        differ from its closest such case.

        Returns:
            The lines, each ending with the test and request number that sent the case.
        """
        closest: dict[str, list[Case]] = defaultdict(list)
        for case in self.new.all:
            closest[case.heading].append(case)
        lines = []
        for case in self.lost:
            detail = case.line
            if near := closest[case.heading]:
                changes = min((case.changes(other) for other in near), key=lambda found: (len(found), found))
                shown = [f"{path}={old or '<absent>'} [new sends {new or '<absent>'}]" for path, old, new in changes]
                detail = f"{case.heading} {', '.join(shown)}"
            witness = self.original.witness[case]
            test = ".".join(witness.test.rsplit(".", 2)[-2:])
            lines.append(f"{detail}  [{test} #{witness.number}]")
        return lines

    def summary(self) -> str:
        """Count the cases on both sides.

        Returns:
            One line with the original, kept, lost and new counts.
        """
        original, new = self.original.all, self.new.all
        return (
            f"{len(original)} original cases, {len(original & new)} kept, {len(original - new)} lost,"
            f" {len(new - original)} new"
        )
