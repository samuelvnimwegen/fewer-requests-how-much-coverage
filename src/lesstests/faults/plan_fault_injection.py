"""Draw response fault families and the tests that received them."""

import json
import random
from collections import Counter, defaultdict, deque
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from itertools import islice, pairwise
from pathlib import Path
from statistics import median
from typing import Any, Self

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.faults.fault_discovery import FaultInventory
from lesstests.faults.fault_injection_conditions import CaseRule
from lesstests.faults.fault_types import FaultFamily
from lesstests.privacy import write_private
from lesstests.record.recording_reset import EveryClass
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import Outcome


@dataclass(slots=True)
class FaultTrial:
    """A family and the tests chosen from its receivers."""

    family: FaultFamily
    tests: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Turn the trial into JSON friendly data.

        Returns:
            The family with its rule and the chosen tests.
        """
        return {"family": self.family.to_dict(), "tests": self.tests}


@dataclass(slots=True)
class FaultPlan:
    """The sampled families, healthy outcomes and costs used for a run."""

    recording: str
    seed: int
    test_limit: int
    population: dict[str, int]
    trials: list[FaultTrial]
    inventory: dict[str, int]
    reset_seconds: float | None
    times: dict[str, float]

    @staticmethod
    def _rounds(groups: list[Iterator[FaultFamily]], rng: random.Random) -> Iterator[FaultFamily]:
        """Shuffle the starting order and visit each group once per round.

        Yields:
            One family from each group that still has families.
        """
        rng.shuffle(groups)
        active = deque(groups)
        while active:
            group = active.popleft()
            if (family := next(group, None)) is not None:
                yield family
                active.append(group)

    @classmethod
    def build(cls, recording: Recording, size: int, seed: int, limit: int = 3) -> Self:
        """Sample passing receivers and estimate the cost of the schedule.

        Returns:
            A plan in the format read by the live runner.
        """
        meta = recording.meta()
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        records = recording.records()
        inventory = FaultInventory.from_records(records, api)
        passing = {r.test.id for r in records if r.outcome == Outcome.PASSED and not r.errors}
        groups: dict[str, dict[str, list[FaultFamily]]] = defaultdict(lambda: defaultdict(list))
        population: Counter[str] = Counter()
        for family, receivers in inventory.receivers.items():
            if not receivers.isdisjoint(passing):
                groups[family.kind][family.operation].append(family)
                population[family.kind] += 1

        families = random.Random(f"families:{seed}")
        receivers_rng = random.Random(f"receivers:{seed}")
        kinds = []
        for operations in groups.values():
            for bucket in operations.values():
                families.shuffle(bucket)
            kinds.append(cls._rounds([iter(bucket) for bucket in operations.values()], families))
        trials = []
        for family in islice(cls._rounds(kinds, families), size):
            tests = sorted(inventory.receivers[family] & passing)
            if len(tests) > limit:
                tests = sorted(receivers_rng.sample(tests, limit))
            trials.append(FaultTrial(family, tests))

        class_reset = meta.get("reset") == EveryClass.NAME
        ordered = sorted(
            (((recording.tests_folder / f"{r.test.id}.json").stat().st_mtime, r) for r in records),
            key=lambda item: item[0],
        )
        gaps = [
            end - start - current.seconds
            for (start, previous), (end, current) in pairwise(ordered)
            if (not class_reset or previous.test.class_name != current.test.class_name)
            and end - start >= current.seconds
        ]
        counts = dict(Counter(f.kind for f in inventory.receivers))
        reset = median(gaps) if gaps else None
        times = {r.test.id: r.seconds for r in records}
        return cls(str(recording.folder.resolve()), seed, limit, dict(population), trials, counts, reset, times)

    def report(self, first: int | None = None) -> dict[str, Any]:
        """Return the cost of a plan prefix.

        Returns:
            The sampling frame and estimate.
        """
        trials = self.trials[:first]
        pairs = [t for trial in trials for t in trial.tests]
        runs = 2 * len(pairs)
        jvm = 2 * sum(self.times[t] for t in pairs)
        return {
            "seed": self.seed,
            "test_limit": self.test_limit,
            "interpretation": "Not caught by the sampled tests leaves other receivers unknown.",
            "inventory": self.inventory,
            "excluded_without_passing_error_free_receiver": {
                k: n - self.population.get(k, 0) for k, n in self.inventory.items()
            },
            "eligible": self.population,
            "sampled": dict(Counter(t.family.kind for t in trials)),
            "inventory_total": sum(self.inventory.values()),
            "eligible_total": sum(self.population.values()),
            "families": len(trials),
            "fault_pairs": len(pairs),
            "healthy_controls": len(pairs),
            "seconds_per_reset": self.reset_seconds,
            "cost_basis": "One control and one fault per pair before exclusions or repeat checks on catches.",
            "estimated_seconds": None if self.reset_seconds is None else jvm + runs * self.reset_seconds,
        }

    def to_dict(self) -> dict[str, Any]:
        """Turn the plan into JSON friendly data.

        Returns:
            The plan as a dict, with each rule under the key of its kind.
        """
        return {**asdict(self), "trials": [trial.to_dict() for trial in self.trials]}

    def save(self, path: Path) -> None:
        """Write the plan with its short report."""
        data = {**self.to_dict(), "report": self.report(), "first_20": self.report(20)}
        write_private(path, json.dumps(data, indent=1))

    @classmethod
    def load(cls, path: Path) -> Self:
        """Return the saved plan.

        Returns:
            The ordered schedule.
        """
        text = path.read_text(encoding="utf-8")
        raw = json.loads(text)
        raw.pop("report")
        raw.pop("first_20")

        rows = raw["trials"]

        # Only the content of a rule is read with exact numbers. Every other value is read as before.
        if any("rule" in row["family"] for row in rows):
            exact = json.loads(text, parse_float=CaseRule.exact, parse_constant=CaseRule.exact)
            for row, precise in zip(rows, exact["trials"], strict=True):
                if "rule" in row["family"]:
                    row["family"]["rule"] = precise["family"]["rule"]
        raw["trials"] = [FaultTrial(FaultFamily.from_dict(row["family"]), row["tests"]) for row in rows]
        return cls(**raw)
