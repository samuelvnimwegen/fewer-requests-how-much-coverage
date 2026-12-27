"""The cases of a recording, and the cases one recording loses against another."""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from lesstests.cases.case import Case, SentRequest
from lesstests.cases.origins import Origins, RunIds
from lesstests.privacy import NESTED_CREDENTIAL, message
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import Outcome


@dataclass(slots=True)
class RecordingCases:
    """Every case of one recording, with the tests that sent it."""

    # The HTTPS recorder hides every credential behind this value.
    REDACTED = "<redacted>"

    by_test: dict[str, set[Case]]
    witness: dict[Case, SentRequest] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)
    requests: dict[str, int] = field(default_factory=dict)

    @classmethod
    def read(cls, recording: Recording, origins: Callable[[], Origins] = RunIds) -> "RecordingCases":
        """Build the cases of every test with fresh origins, in the order the tests ran.

        The recording keeps no run order, so it is a guess: the `Date` header of each test's first answer, then
        the time its record was saved, then the test id.

        Returns:
            The cases.

        Raises:
            ValueError: If two records carry the same test id.
        """
        records = sorted(recording.records(), key=lambda record: cls._started(recording, record))

        # Two records of one test would add up their cases but keep one request count.
        if len({record.test.id for record in records}) != len(records):
            raise ValueError(f"{recording.folder} holds two records with the same test id")
        rule = origins()
        cases = cls({record.test.id: set() for record in records})
        users = (SentRequest(r.test.id, 0, ex).user for r in records for ex in r.exchanges)
        main = next((user for user in users if user and user != cls.REDACTED), None)
        for record in records:
            cases.requests[record.test.id] = record.requests
            if record.outcome is not Outcome.PASSED:
                cases.failed.append(record.test.id)
            for number, exchange in enumerate(record.exchanges, 1):
                sent = SentRequest(record.test.id, number, exchange)
                inputs = rule.inputs(sent)

                # Only the role of the caller counts, so a run with other credentials still matches.
                if mark := cls._user(sent.user, main):
                    inputs.fields.append(("$user", mark))
                case = Case.of(sent, inputs)
                cases.by_test[record.test.id].add(case)
                cases.witness.setdefault(case, sent)
                rule.learn(sent)
        return cases

    @classmethod
    def _user(cls, user: str | None, main: str | None) -> str | None:
        """Name the role of the caller. Only the role counts, so a run with other credentials still matches.

        Returns:
            None for the main user, else `no user`, `unknown user` for a hidden value, or `another user`.
        """
        if not user:
            return "no user"
        if user == cls.REDACTED:
            return "unknown user"
        return None if user == main else "another user"

    @staticmethod
    def _started(recording: Recording, record: RecordedTest) -> tuple[float, int, str]:
        """Sort key for run order. A test without a readable `Date` header uses the time its record was saved.

        Returns:
            The time of the first answer, the save time of the record and the test id.
        """
        first = SentRequest(record.test.id, 1, record.exchanges[0]).when if record.exchanges else None
        path = recording.tests_folder / f"{record.test.id}.json"
        saved = path.stat().st_mtime_ns if path.exists() else 0
        return (saved / 1e9 if first is None else first, saved, record.test.id)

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

    @staticmethod
    def _safe(heading: str, inputs: list[tuple[str, str]], separator: str) -> str:
        """Hide a credential and every later value, but keep the query names that tell two cases apart.

        Returns:
            The heading and its inputs. A body name after a credential can be data, so it stays hidden too.
        """
        shown = message(heading)
        after = shown != heading
        parts = []
        for path, value in inputs:
            named = path.startswith("?") or not after
            text = f"{path}={value}"
            after = after or message(text) != text
            if after or NESTED_CREDENTIAL.search(path):
                text = f"{message(path)}=(hidden)" if named else "(hidden)"
            parts.append(text)
        return f"{shown} {separator.join(parts)}".rstrip()

    def lines(self) -> list[str]:
        """Write one line per lost case, without credentials.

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
            inputs = [(path, case.shown(value)) for path, value in case.fields]
            near = closest[case.heading]
            if near:
                changes = min((case.changes(other) for other in near), key=lambda found: (len(found), found))
                inputs = [(path, f"{old} [new sends {new}]") for path, old, new in changes]
            detail = self._safe(case.heading, inputs, ", " if near else " ")
            witness = self.original.witness[case]
            test = ".".join(witness.test.rsplit(".", 2)[-2:])
            lines.append(f"{detail}  [{message(test)} #{witness.number}]")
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
