"""Draw response fault families and the tests that received them."""

import random
from collections import Counter, defaultdict, deque
from collections.abc import Iterator, Sequence
from itertools import islice, pairwise, zip_longest
from pathlib import Path
from statistics import median
from typing import Self

from lesstests.faults.cases import AnswerIndex, CaseDraw, ChosenValues
from lesstests.faults.faults import FaultFamily
from lesstests.faults.inventory import FaultInventory
from lesstests.faults.run import FaultPlan as _SavedFaultPlan
from lesstests.faults.run import FaultTrial
from lesstests.http.api import ApiDescription
from lesstests.record.recording import EveryClass, RecordedTest, Recording
from lesstests.subject.java import Outcome
from lesstests.subject.subjects import SUBJECTS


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

    @staticmethod
    def _sound(record: RecordedTest) -> bool:
        """Check one recorded test.

        Returns:
            Whether it passed with no proxy errors.
        """
        return record.outcome == Outcome.PASSED and not record.errors

    @staticmethod
    def _trial(family: FaultFamily, receivers: set[str], limit: int, rng: random.Random) -> FaultTrial:
        """Sample the tests of one family.

        Returns:
            The family with at most `limit` of its receivers.
        """
        tests = sorted(receivers)
        return FaultTrial(family, sorted(rng.sample(tests, limit)) if len(tests) > limit else tests)

    @staticmethod
    def _evidence(
        recording: Recording, records: list[RecordedTest], healthy: Sequence[Recording]
    ) -> list[list[RecordedTest]]:
        """Read the other healthy recordings that check the rules of a case draw.

        Returns:
            The records of each of them.

        Raises:
            ValueError: If none is given, or one is the recording of the draw or holds other tests.
        """
        if not healthy:
            raise ValueError("Case families need at least one other healthy recording of the same tests")
        tests = {record.test.id for record in records}
        evidence = []
        for other in healthy:
            if other.folder.resolve() == recording.folder.resolve():
                raise ValueError(f"{other.folder} is the recording of the draw, so it cannot check the draw")
            rows = other.records()
            if not tests or {record.test.id for record in rows} != tests:
                raise ValueError(f"{other.folder} does not hold the same tests as the recording of the draw")
            evidence.append(rows)
        return evidence

    @classmethod
    def build(
        cls,
        recording: Recording,
        size: int,
        seed: int,
        limit: int = 3,
        cases: int = 0,
        healthy: Sequence[Recording] = (),
    ) -> Self:
        """Sample passing receivers and estimate the cost of the schedule.

        Args:
            recording: The recording to draw from.
            size: The number of whole operation families.
            seed: The seed of every draw.
            limit: The most tests per family.
            cases: The number of case families, which carry a rule.
            healthy: Other healthy recordings of the same tests, which check each rule.

        Returns:
            A plan in the format read by the live runner.

        Raises:
            ValueError: If the number of case families is below zero.
        """
        if cases < 0:
            raise ValueError("The number of case families must be 0 or more")
        meta = recording.meta()
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        inventory = FaultInventory.build(recording, api)
        records = recording.records()
        passing = {r.test.id for r in records if cls._sound(r)}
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
        whole = [
            cls._trial(f, inventory.receivers[f] & passing, limit, receivers_rng)
            for f in islice(cls._rounds(kinds, families), size)
        ]
        drawn: list[FaultTrial] = []
        facts: dict[str, object] = {}
        if cases:
            subject = SUBJECTS.get(meta.get("subject", ""))
            chosen = ChosenValues(
                frozenset(name.lower() for name in subject.made_up_fields) if subject else frozenset()
            )
            evidence = cls._evidence(recording, records, healthy)

            # A test that failed in one recording gives no evidence that a rule fits it in every run.
            sound = passing.intersection(*({r.test.id for r in rows if cls._sound(r)} for rows in evidence))
            others = [AnswerIndex(rows, api) for rows in evidence]
            draw = CaseDraw(AnswerIndex(records, api), others, chosen, sound, seed)

            # The case families sample with a generator of their own, so they leave the other receivers alone.
            case_rng = random.Random(f"case receivers:{seed}")
            drawn = [cls._trial(family, tests, limit, case_rng) for family, tests in draw.draw(cases)]
            facts = {
                "asked": cases,
                "stability_checked_against": [str(other.folder.resolve()) for other in healthy],
                "rejected": dict(draw.rejected),
            }

        # A case family and a whole operation family take turns, so a plan prefix holds both.
        trials = [trial for pair in zip_longest(drawn, whole) for trial in pair if trial]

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
        folder = str(recording.folder.resolve())
        return cls(folder, seed, limit, dict(population), trials, counts, reset, times, facts)
