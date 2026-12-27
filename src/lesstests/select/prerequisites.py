"""Read the prerequisites and isolated outcomes for one Java recording."""

import json
from collections.abc import Iterable
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any, Self

from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome


@dataclass(frozen=True)
class Prerequisites:
    """Direct requirements and the tests that did not pass with a fresh service."""

    requires: dict[JavaTest, list[JavaTest]]
    failed_alone: set[JavaTest]

    @staticmethod
    def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Repeated key in prerequisites")
        return result

    @classmethod
    def read(cls, path: Path, recording: Recording) -> Self:
        """Check the file against the recording before measuring coverage.

        Returns:
            The direct edges and isolated failures.

        Raises:
            ValueError: If the input is malformed, cyclic or missing isolated outcomes for shared state.
        """
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=cls._unique)
        fields = {"requires", "failed_alone"}
        if not isinstance(raw, dict) or not isinstance(raw.get("requires"), dict) or raw.keys() - fields:
            raise ValueError("Expected requires and optionally failed_alone")
        records = recording.records()
        known = {record.test.id: record.test for record in records}

        def test(name: str) -> JavaTest:
            if not isinstance(name, str) or name not in known:
                raise ValueError(f"Unknown test in prerequisites: {name}")
            return known[name]

        def tests(names: list[str]) -> list[JavaTest]:
            if not isinstance(names, list):
                raise ValueError("Expected a list of test ids")
            return [test(name) for name in names]

        requires = {test(name): tests(names) for name, names in raw["requires"].items()}
        try:
            TopologicalSorter(requires).prepare()
        except CycleError as error:
            raise ValueError("Prerequisites contain a cycle") from error
        if "failed_alone" in raw:
            return cls(requires, set(tests(raw["failed_alone"])))
        meta = recording.meta()
        if meta.get("reset") or meta.get("policy", "every-test") != "every-test" or meta.get("image") == "live API":
            raise ValueError("Supply failed_alone from a run with a fresh service for each test")
        return cls(requires, {record.test for record in records if record.outcome is not Outcome.PASSED})

    def eligible(self, pool: Iterable[JavaTest]) -> list[JavaTest]:
        """Remove tests that need a test outside the pool, including through a chain.

        Returns:
            The eligible tests in the usual id order.
        """
        allowed = set(pool)
        for test in TopologicalSorter(self.requires).static_order():
            if not allowed.issuperset(self.requires.get(test, [])):
                allowed.discard(test)
        return sorted(allowed)

    def edges(self, pool: Iterable[JavaTest]) -> list[tuple[JavaTest, JavaTest]]:
        """List the constraints for the eligible pool.

        Returns:
            Each test paired with each direct prerequisite.
        """
        return [(test, needed) for test in pool for needed in self.requires.get(test, [])]

    def count(self, tests: list[JavaTest]) -> int:
        """Count isolated failures.

        Returns:
            The number kept, including any prerequisites.
        """
        return len(self.failed_alone.intersection(tests))

    def to_dict(self) -> dict[str, Any]:
        """Save the inputs used by the selector.

        Returns:
            The checked lists of ids.
        """
        return {
            "requires": {test.id: [parent.id for parent in parents] for test, parents in self.requires.items()},
            "failed_alone": sorted(test.id for test in self.failed_alone),
        }
