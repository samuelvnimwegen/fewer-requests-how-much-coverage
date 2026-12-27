"""The coverage of all saved traffic next to the coverage of the tests with a verdict."""

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Self

from lesstests.coverage.jacoco import CodeCheck
from lesstests.coverage.restcov import CoverageSet, Criterion, RestCov, SuiteCoverage
from lesstests.coverage.values import ParameterValues
from lesstests.privacy import write_private
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import Outcome


@dataclass(frozen=True, slots=True)
class CoverageScope:
    """The tests of one scope, the requests they sent and the items they reached together."""

    tests: int
    requests: int
    items: CoverageSet

    @classmethod
    def of(cls, records: Iterable[RecordedTest], items: CoverageSet) -> Self:
        """Count the tests and requests of some records.

        Returns:
            The scope.
        """
        requests = [record.requests for record in records]
        return cls(len(requests), sum(requests), items)

    def to_dict(self, criteria: Iterable[Criterion]) -> dict[str, Any]:
        """Turn the scope into JSON friendly data.

        Returns:
            The totals and the items per criterion.
        """
        per_criterion = {criterion.value: self.items.count(criterion) for criterion in criteria}
        return {"tests": self.tests, "requests": self.requests, "items": len(self.items), "criteria": per_criterion}


@dataclass(frozen=True, slots=True)
class CodeComparison:
    """The server code both scopes covered. `observed` is None when a test without a verdict has no dump."""

    observed: CodeCheck | None
    eligible: CodeCheck

    SCOPE: ClassVar[str] = "JaCoCo counts of the subject's server classes, with the startup of the server included"

    def to_dict(self) -> dict[str, Any]:
        """Turn the counts into JSON friendly data.

        Returns:
            What JaCoCo counted, and the counts per scope.
        """
        observed = self.observed.to_dict() if self.observed else None
        return {"scope": self.SCOPE, "observed": observed, "eligible": self.eligible.to_dict()}

    def report(self) -> str:
        """Write the counts for the console.

        Returns:
            One line per scope and a note about classes without a class file.
        """
        observed = self.observed.covered.to_dict() if self.observed else "not counted, a test has no dump"
        lines = [
            f"Server code. {self.SCOPE}.",
            f"  observed: {observed}",
            f"  eligible: {self.eligible.covered.to_dict()}",
        ]
        if missing := (self.observed or self.eligible).missing:
            lines.append(f"{len(missing)} of the classes ran without a class file, such as {missing[0]}")
        return "\n".join(lines)


@dataclass(slots=True)
class CoverageComparison:
    """Raw observed coverage against the eligible coverage that selection and benchmarks use.

    Observed counts every saved test. Eligible leaves out the tests without a verdict.
    """

    observed: CoverageScope
    eligible: CoverageScope
    documented: dict[str, int]
    left_out: list[RecordedTest] = field(default_factory=list)
    code: CodeComparison | None = None

    FILE: ClassVar[str] = "coverage-comparison.json"
    FOLDER: ClassVar[str] = "observed"

    @classmethod
    def measure(
        cls,
        recording: Recording,
        restcov: RestCov,
        eligible: SuiteCoverage,
        values: ParameterValues | None,
        out: Path,
    ) -> Self:
        """Measure the saved traffic that eligible coverage leaves out.

        RESTCov only runs again when a test without a verdict sent a request.

        Returns:
            Both scopes.

        Raises:
            ValueError: If RESTCov finds fewer items in all traffic than in a part of it.
        """
        records = recording.records()
        left_out = [record for record in records if record.outcome is Outcome.ERROR]
        items = eligible.full
        if any(record.requests for record in left_out):
            tests = [record.test for record in records]
            whole = SuiteCoverage.whole(recording, restcov, tests, out / cls.FOLDER).items()
            if gone := eligible.full.only(Criterion.restcov()) - whole:
                raise ValueError(f"RESTCov lost {len(gone)} items when it read the traffic of more tests")
            items = items | whole
            if values is not None:
                items = CoverageSet.union([items, *values.count(left_out).per_test.values()])
        kept = [record for record in records if record.outcome is not Outcome.ERROR]
        return cls(CoverageScope.of(records, items), CoverageScope.of(kept, eligible.full), eligible.totals, left_out)

    @property
    def criteria(self) -> list[Criterion]:
        """The criteria that were counted. Parameter values need an API description."""
        return [criterion for criterion in Criterion if criterion.value in self.documented]

    def to_dict(self) -> dict[str, Any]:
        """Turn the comparison into JSON friendly data.

        Returns:
            Both scopes, the documented totals and what only the left out tests reached.
        """
        return {
            "observed": self.observed.to_dict(self.criteria),
            "eligible": self.eligible.to_dict(self.criteria),
            "documented": self.documented,
            "without_verdict": [{"test": record.test.id, "requests": record.requests} for record in self.left_out],
            "only_observed": (self.observed.items - self.eligible.items).to_list(),
            "server_code": self.code.to_dict() if self.code else None,
        }

    def save(self, folder: Path) -> None:
        """Write the comparison next to the coverage it describes."""
        write_private(folder / self.FILE, json.dumps(self.to_dict(), indent=1))

    def report(self) -> str:
        """Write both scopes as a table for the console.

        Returns:
            The table and what its columns mean.
        """
        rows: list[tuple[str, int, int, int | str]] = [
            ("tests", self.observed.tests, self.eligible.tests, ""),
            ("requests", self.observed.requests, self.eligible.requests, ""),
        ]
        rows += [
            (
                criterion.value,
                self.observed.items.count(criterion),
                self.eligible.items.count(criterion),
                self.documented[criterion.value],
            )
            for criterion in self.criteria
        ]
        rows.append(
            ("all items", len(self.observed.items), len(self.eligible.items), sum(self.documented.values())),
        )
        lines = [
            "Observed counts all saved traffic. Eligible leaves out tests without a verdict. Selection uses eligible.",
            f"{'':<16}{'observed':>10}{'eligible':>10}{'documented':>12}",
        ]
        lines += [f"{name:<16}{seen:>10}{kept:>10}{total:>12}".rstrip() for name, seen, kept, total in rows]
        if extra := len(self.observed.items) - len(self.eligible.items):
            lines.append(f"Items that only tests without a verdict reached: {extra}")
        return "\n".join(lines)
