"""The two suites the scope names: the regression suite and the smoke suite, for Selected and for Greedy."""

from dataclasses import dataclass
from typing import Any

from lesstests.coverage.restcov import CoverageSet, Criterion, SuiteCoverage
from lesstests.select.baselines import Greedy
from lesstests.select.selection import CoverageMatrix, CoverageSelector, SmallestCover
from lesstests.subject.java import JavaTest


@dataclass(frozen=True, slots=True)
class NamedSuite:
    """One named suite of one picker, with what it reaches."""

    suite: str
    version: str
    tests: list[JavaTest]
    coverage: CoverageSet
    requests: int

    @property
    def name(self) -> str:
        """Name the suite for its folders, like `smoke-greedy`."""
        return f"{self.suite}-{self.version}"

    def to_dict(self, full: CoverageSet) -> dict[str, Any]:
        """Turn the suite into JSON friendly data.

        Returns:
            The suite as a dict, with the items it loses against the full suite.
        """
        missing = full - self.coverage
        return {
            "suite": self.suite,
            "version": self.version,
            "kept": len(self.tests),
            "requests": self.requests,
            "lost": {**missing.counts(), "all": len(missing)},
            "tests": [test.id for test in self.tests],
        }


class NamedSuites:
    """Builds the fewest tests that keep a chosen set of items, with no budget.

    The regression suite keeps every RESTCov item the eligible tests reach. The smoke suite keeps every operation.
    """

    TARGETS: dict[str, frozenset[Criterion]] = {
        "regression": frozenset(Criterion.restcov()),
        "smoke": frozenset({Criterion.OPERATION}),
    }
    _VERSIONS = {CoverageSelector.name: "Selected", Greedy.name: "Greedy"}

    def __init__(
        self, matrix: CoverageMatrix[JavaTest], coverage: SuiteCoverage, requests: dict[JavaTest, int]
    ) -> None:
        """Keep the eligible pool."""
        self._matrix = matrix
        self._coverage = coverage
        self._requests = requests

    def build(self, greedy: bool) -> list[NamedSuite]:
        """Pick both suites with the exact program of the smallest cover and, when asked, with Greedy.

        Returns:
            The suites, the regression suites first.
        """
        candidates = {test: self._coverage.per_test[test] for test in self._matrix.tests}
        reached = self._coverage.of(self._matrix.tests)
        found = []
        for suite, criteria in self.TARGETS.items():
            target = CoverageSet(item for item in reached.items if item.criterion in criteria)
            exact = SmallestCover().select(candidates, self._requests, target, requires=self._matrix.requires)
            picks = {CoverageSelector.name: exact}
            if greedy:
                picks[Greedy.name] = Greedy().cover(self._matrix, criteria)
            for version, tests in picks.items():
                requests = sum(self._requests[test] for test in tests)
                found.append(NamedSuite(suite, version, tests, self._coverage.of(tests), requests))
        return found

    @classmethod
    def table(cls, suites: list[dict[str, Any]], labels: dict[Criterion, str]) -> list[str]:
        """Write the size of each saved suite and the items it loses against the full suite.

        Returns:
            The table lines.
        """
        columns = [*labels.values(), "All"]
        greedy = any(suite["version"] == Greedy.name for suite in suites)
        lines = [
            "## Regression and smoke suites",
            "",
            "The regression suite is the fewest tests that keep every RESTCov item the pool reaches. The smoke suite "
            "is the fewest tests that keep every operation they reach. Selected finds them with the exact program. "
            + ("Greedy stops adding tests when the set is reached. " if greedy else "")
            + "The item columns count what the suite loses against the full suite.",
            "",
            "| Suite | Version | Tests | Requests | " + " | ".join(columns) + " |",
            "|---|---|---:|---:|" + "---:|" * len(columns),
        ]
        for suite in suites:
            lost = [str(suite["lost"][key]) for key in [*(criterion.value for criterion in labels), "all"]]
            name = cls._VERSIONS.get(suite["version"], suite["version"])
            cells = [suite["suite"].capitalize(), name, str(suite["kept"]), str(suite["requests"]), *lost]
            lines.append("| " + " | ".join(cells) + " |")
        return lines
