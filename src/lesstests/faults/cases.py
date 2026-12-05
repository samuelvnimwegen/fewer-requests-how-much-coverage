"""Draw fault families that hit one case of an operation."""

import random
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from itertools import zip_longest
from typing import Any, ClassVar

from lesstests.faults.faults import FaultFamily, FieldPath, JsonDocument, ResponseFaults
from lesstests.faults.rules import CaseRule, RequestValues, TrueValue
from lesstests.http.api import ApiDescription
from lesstests.record.recording import RecordedTest

type Group = tuple[str, str | None, int]


@dataclass(frozen=True, slots=True)
class ChosenValues:
    """Tell the values a test chose from the ones a server, a clock or a random helper made."""

    extra: frozenset[str] = frozenset()

    # Ids and dates differ from run to run, so a rule on them would fit no answer of the next run.
    MADE_UP: ClassVar[re.Pattern[str]] = re.compile(
        r"^(?i:id)$|(Id|Ids|ID|_id|_ids|On|At)$|(?i:uuid|guid|date|time|created|updated|modified)|[dD]ay|[mM]onth|[yY]ear"
    )
    CODE: ClassVar[re.Pattern[str]] = re.compile(r"[A-Za-z]+(\.[A-Za-z]+)+")

    def made_up(self, name: str | None) -> bool:
        """Check a field name against the built in pattern and the names of the subject.

        Returns:
            Whether the value under this name is left out of every rule.
        """
        return name is not None and (name.lower() in self.extra or bool(self.MADE_UP.search(name)))

    def of_request(self, body: Any) -> tuple[tuple[str, Any], ...]:
        """Keep the top level numbers and booleans of a request body. A text is left out, since it may be a random name.

        Returns:
            The chosen fields with their values, in name order.
        """
        chosen: dict[str, Any] = {}
        for name, value in body.items() if isinstance(body, dict) else ():
            if isinstance(value, (bool, int, float, Decimal)) and not self.made_up(name):
                try:
                    # A saved plan holds a decimal as a float, so one that a float cannot hold exactly is left out.
                    chosen[name] = CaseRule.number(str(value)) if isinstance(value, Decimal) else value
                except ValueError:
                    continue
        return tuple(sorted(chosen.items()))

    def true_value(self, path: FieldPath, value: Any) -> bool:
        """Check a value of an answer. It must be a number or a dotted code such as `loan.active` in a named field.

        Returns:
            Whether a rule may hold this value.
        """
        if not path or path[-1] is None or any(self.made_up(name) for name in path) or isinstance(value, bool):
            return False
        return isinstance(value, (int, float)) or (isinstance(value, str) and bool(self.CODE.fullmatch(value)))


@dataclass(slots=True)
class Answer:
    """One recorded answer with what a rule can see of it."""

    test: str
    request: Any
    fields: dict[tuple[FieldPath, str], list[Any]]


class AnswerIndex:
    """The answers of one recording by operation, command and status."""

    def __init__(self, records: Iterable[RecordedTest], api: ApiDescription) -> None:
        """Read every answer of a documented operation."""
        match = lru_cache(maxsize=8192)(api.match)
        self.groups: dict[Group, list[Answer]] = defaultdict(list)
        for record in records:
            for exchange in record.exchanges:
                operation = match(exchange.request.method, exchange.request.target)
                if operation is None:
                    continue
                faults = ResponseFaults(operation.name, exchange)
                fields: dict[tuple[FieldPath, str], list[Any]] = defaultdict(list)
                if document := JsonDocument.read(exchange):
                    for candidate in faults.candidates(document):
                        fields[candidate.family.path, candidate.family.change].append(candidate.location.value)
                group = (operation.name, faults.status.command, faults.status.status)
                self.groups[group].append(Answer(record.test.id, CaseRule.request_of(exchange), dict(fields)))

    def hits(self, family: FaultFamily) -> dict[str, list[int]]:
        """Find the answers that the proxy could change for a family with its rule.

        Returns:
            Per test, the places of these answers among its calls of the operation with that command and status.
        """
        hits: dict[str, list[int]] = defaultdict(list)
        calls: Counter[str] = Counter()
        for answer in self.groups.get((family.operation, family.command, family.status), ()):
            values = answer.fields.get((family.path, family.change))
            if values is not None and (family.rule is None or family.rule.allows(answer.request, values)):
                hits[answer.test].append(calls[answer.test])
            calls[answer.test] += 1
        return dict(hits)


class CaseDraw:
    """Draw case families from one recording and check each against other healthy recordings of the same tests."""

    VALUE_CHANGES = ("wrong value.number", "wrong value.string", "missing field")

    def __init__(
        self, index: AnswerIndex, others: Sequence[AnswerIndex], chosen: ChosenValues, passing: set[str], seed: int
    ) -> None:
        """Keep the recordings and count what the checks reject."""
        self._index = index
        self._others = others
        self._chosen = chosen
        self._passing = passing
        self._seed = seed
        self.rejected: Counter[str] = Counter()

    @staticmethod
    def _key(value: Any) -> tuple[bool, Any]:
        """Give equal values one key, as `CaseRule.same` compares them. True is not 1, and 1e23 is 10 ** 23.

        Returns:
            The key of a JSON scalar.
        """
        return isinstance(value, bool), Decimal(repr(value)) if isinstance(value, float) else value

    def _by_request(self, rng: random.Random) -> dict[str, list[list[FaultFamily]]]:
        """List the cases by chosen request values. Each can change any field of its first answer.

        Returns:
            Per operation, the cases with their families in a random order.
        """
        buckets: dict[str, list[list[FaultFamily]]] = defaultdict(list)
        seen: set[tuple[Any, ...]] = set()
        for group, answers in self._index.groups.items():
            for answer in answers:
                values = self._chosen.of_request(answer.request)
                key = (group, tuple((name, self._key(value)) for name, value in values))
                if values and answer.fields and key not in seen:
                    seen.add(key)
                    rule = RequestValues(values)
                    families = [FaultFamily(*group, path, change, rule) for path, change in answer.fields]
                    rng.shuffle(families)
                    buckets[group[0]].append(families)
        return buckets

    def _by_value(self, rng: random.Random) -> dict[str, list[list[FaultFamily]]]:
        """List the cases by true value of a field. Each can take any change that fits the value.

        Returns:
            Per operation, the cases with their families in a random order.
        """
        changes: dict[tuple[Group, FieldPath, tuple[bool, Any]], tuple[Any, set[str]]] = {}
        for group, answers in self._index.groups.items():
            for answer in answers:
                for (path, change), values in answer.fields.items():
                    if change in self.VALUE_CHANGES:
                        for value in values:
                            if self._chosen.true_value(path, value):
                                changes.setdefault((group, path, self._key(value)), (value, set()))[1].add(change)
        buckets: dict[str, list[list[FaultFamily]]] = defaultdict(list)
        for (group, path, _), (value, kinds) in changes.items():
            families = [FaultFamily(*group, path, change, TrueValue(value)) for change in sorted(kinds)]
            rng.shuffle(families)
            buckets[group[0]].append(families)
        return buckets

    def _receivers(self, family: FaultFamily) -> set[str]:
        """Check that a rule narrows its family, fits every recording alike and reaches a passing test.

        Returns:
            The passing tests that receive the family, or no test when a check rejects it.
        """
        hits = self._index.hits(family)
        changeable = self._index.hits(family.whole)

        # An answer without the field can't be changed at all, so it must not make a rule look narrow.
        if sum(map(len, hits.values())) >= sum(map(len, changeable.values())):
            self.rejected["no narrowing"] += 1

        # Equal counts are not enough, since a value can move to another call of the same test between runs.
        elif any(other.hits(family) != hits for other in self._others):
            self.rejected["not stable"] += 1
        elif self._passing.isdisjoint(hits):
            self.rejected["no passing receiver"] += 1
        else:
            return self._passing & hits.keys()
        return set()

    def _checked(self, part: str, size: int) -> list[tuple[FaultFamily, set[str]]]:
        """Give every operation a turn per round and keep the families that pass the checks.

        Returns:
            At most `size` families of one rule kind with their passing receivers.
        """
        rng = random.Random(f"cases:{part}:{self._seed}")
        buckets = self._by_request(rng) if part == RequestValues.KEY else self._by_value(rng)
        queues = [buckets[name] for name in sorted(buckets)]
        for queue in queues:
            rng.shuffle(queue)
        rng.shuffle(queues)
        turns: Iterator[list[FaultFamily]] = (c for row in zip_longest(*queues) for c in row if c is not None)
        kept: list[tuple[FaultFamily, set[str]]] = []
        while len(kept) < size and (families := next(turns, None)) is not None:
            # A case is only lost when none of its fields and changes passes the checks.
            checked = ((family, self._receivers(family)) for family in families)
            if found := next((pair for pair in checked if pair[1]), None):
                kept.append(found)
        return kept

    def draw(self, size: int) -> list[tuple[FaultFamily, set[str]]]:
        """Draw half of the families per rule kind. A kind with too few cases gives its places to the other.

        Returns:
            The families with their passing receivers, the two kinds in turns.
        """
        request, value = self._checked(RequestValues.KEY, size), self._checked(TrueValue.KEY, size)
        first = min(len(request), max(size // 2, size - len(value)))
        pairs = zip_longest(request[:first], value[: size - first])
        return [item for pair in pairs for item in pair if item is not None]
