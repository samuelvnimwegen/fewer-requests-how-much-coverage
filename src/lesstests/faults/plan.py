"""Draw response fault families and the tests that received them."""

import random
from collections import Counter, defaultdict, deque
from collections.abc import Iterator
from itertools import islice, pairwise
from pathlib import Path
from statistics import median
from typing import Self

from lesstests.faults.faults import FaultFamily
from lesstests.faults.inventory import FaultInventory
from lesstests.faults.run import FaultPlan as _SavedFaultPlan
from lesstests.faults.run import FaultTrial
from lesstests.http.api import ApiDescription
from lesstests.record.recording import EveryClass, Recording
from lesstests.subject.java import Outcome


class FaultPlan(_SavedFaultPlan):
    """Give each kind and each operation within it a turn."""

    __slots__ = ()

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
