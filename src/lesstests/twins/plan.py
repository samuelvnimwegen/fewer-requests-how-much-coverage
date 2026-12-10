"""Plans the twins of a reduced suite: which value of which kept request the proxy changes in a copy."""

import hashlib
import json
import random
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, ClassVar, Self

from lesstests.boundary.values import Edge, ValueDomain
from lesstests.coverage.traffic_values import Traffic
from lesstests.http.api import ApiDescription
from lesstests.http.exchange import HttpResponse
from lesstests.http.limits import ApiLimits, Limits
from lesstests.record.recording import RecordedTest
from lesstests.subject.java import Outcome
from lesstests.wire.plan import Change, Extra, Place, WirePlan
from lesstests.wire.rewrite import RequestValues, WireText

ARMS = ("T", "TR", "TF")


@dataclass(frozen=True, slots=True)
class Candidate:
    """A value of a kept request that did not come from an earlier answer, with what the description says of it."""

    place: Place
    value: Any
    limits: Limits | None

    @property
    def text(self) -> bool:
        """Whether the value travels as text, in a query or a path."""
        return self.place.location != Place.BODY

    @property
    def domain(self) -> ValueDomain | None:
        """The type and limits of the value, None for a value without a type such as null."""
        return ValueDomain.of(self.value, self.limits, self.text)

    def same(self, value: Any) -> bool:
        """Check whether a new value would send the same thing again.

        Returns:
            True when the text is the same, and for a body value also the type.
        """
        alike = WireText.of(value) == WireText.of(self.value)
        return alike if self.text else alike and type(value) is type(self.value)

    def inside(self, value: Any) -> bool | None:
        """Check a value against the described limits.

        Returns:
            Whether it keeps every limit, or None when the description gives none.
        """
        limits = self.limits
        if limits is None or not limits.bounded:
            return None
        if limits.listed:
            return WireText.of(value) in {WireText.of(item) for item in limits.listed}
        text = WireText.of(value)
        if limits.kind in ("integer", "number"):
            if isinstance(value, bool) or not re.fullmatch(r"-?\d+(\.\d+)?", text):
                return False
            size, low, high = float(text), limits.lowest, limits.highest
        elif isinstance(value, str):
            size, low, high = len(value), limits.shortest, limits.longest
        else:
            return False
        return (low is None or size >= low) and (high is None or size <= high)


@dataclass(slots=True)
class Carrier:
    """A request of a kept, passing test that twins can copy."""

    test: str
    position: int
    operation: str
    values: dict[Place, Any]
    candidates: list[Candidate]
    _index: dict[Place, Candidate] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        """Index the candidates by place."""
        self._index = {candidate.place: candidate for candidate in self.candidates}

    def candidate(self, place: Place) -> Candidate | None:
        """Find the candidate at a place.

        Returns:
            The candidate, or None when the value there came from an earlier answer.
        """
        return self._index.get(place)

    def differences(self, values: dict[Place, Any]) -> int:
        """Count the places where another request of the same operation holds another value or none.

        Returns:
            The number of places that differ.
        """
        places = set(self.values) | set(values)
        return sum(1 for place in places if WireText.of(self.values.get(place)) != WireText.of(values.get(place)))


@dataclass(frozen=True, slots=True)
class Twin:
    """One copy of a carrier with one change. `source` says where the value came from and `detail` says more."""

    name: str
    position: int
    operation: str
    change: Change
    source: str
    detail: str
    inside: bool | None

    def to_dict(self) -> dict[str, Any]:
        """Turn the twin into JSON friendly data.

        Returns:
            The twin as a dict.
        """
        return {**{key: getattr(self, key) for key in self.__slots__}, "change": self.change.to_dict()}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a twin saved by `to_dict`.

        Returns:
            The twin.
        """
        return cls(**{**raw, "change": Change.from_dict(raw["change"])})


class CarrierFinder:
    """Turns recorded tests into carriers and their candidates."""

    _ELEMENT = re.compile(r">([^<>]+)</")

    def __init__(self, api: ApiDescription, limits: ApiLimits) -> None:
        """Keep the description, which names each operation and its limits."""
        self._api = api
        self._limits = limits

    def requests(self, record: RecordedTest) -> Iterator[tuple[int, RequestValues]]:
        """Read the values of every request of a test.

        Yields:
            The position and the values of each request.
        """
        for position, exchange in enumerate(record.exchanges):
            yield position, RequestValues.of(exchange.request, self._api)

    def carriers(self, record: RecordedTest) -> list[Carrier]:
        """List the requests of one test with the values a twin may change.

        Returns:
            One carrier per request, in the order the test sent them.
        """
        answers: set[str] = set()
        found = []
        for position, values in self.requests(record):
            places = values.places()
            candidates = [
                Candidate(place, value, self._limits_of(values, place))
                for place, value in places.items()
                if value is None or WireText.of(value) not in answers
            ]
            found.append(Carrier(record.test.id, position, values.label, places, candidates))
            answers |= self._answer_values(record.exchanges[position].response)
        return found

    @classmethod
    def _answer_values(cls, response: HttpResponse) -> set[str]:
        """Read the leaf values of a JSON or XML answer as text.

        Returns:
            The values.
        """
        found = {WireText.of(value) for _, value in Traffic.fields(response.body, response.headers)}
        if "xml" in (response.headers.get("Content-Type") or "").lower():
            found |= set(cls._ELEMENT.findall(response.body.data.decode("utf-8", errors="replace")))
        return found

    def _limits_of(self, values: RequestValues, place: Place) -> Limits | None:
        operation = values.operation
        if operation is None or place.location == Place.BODY:
            return self._limits.field(operation, place.path) if operation else None
        return self._limits.parameter(operation, place.location, place.name)


class TwinArm(ABC):
    """One way to fill the twins of a carrier."""

    name: ClassVar[str]

    @abstractmethod
    def fill(self, carrier: Carrier, count: int) -> list[Twin]:
        """Make at most `count` twins for one carrier.

        Returns:
            The twins in the order they are sent.
        """

    @staticmethod
    def draft(carrier: Carrier, candidate: Candidate, value: Any, source: str, detail: str) -> Twin:
        """Change one candidate to a value. The plan names the twin later.

        Returns:
            The twin without a name.
        """
        return Twin(
            "",
            carrier.position,
            carrier.operation,
            Change(candidate.place, value),
            source,
            detail,
            candidate.inside(value),
        )


class EdgeTwins(TwinArm):
    """Arm T: values of dropped tests on the same operation, then off points, then edges."""

    name = "T"

    def __init__(self, dropped: dict[tuple[str, int], list[tuple[Place, Any, str]]]) -> None:
        """Keep the values each carrier got from the dropped requests matched to it."""
        self._dropped = dropped

    def fill(self, carrier: Carrier, count: int) -> list[Twin]:
        """Make the twins in the order of the design.

        Returns:
            The first `count` twins.
        """
        drafts = []
        for place, value, test in self._dropped.get((carrier.test, carrier.position), []):
            candidate = carrier.candidate(place)
            if candidate is not None:
                drafts.append(self.draft(carrier, candidate, value, "dropped", test))
        for source, values in (("off point", ValueDomain.off_points), ("edge", ValueDomain.edges)):
            for candidate in carrier.candidates:
                domain = candidate.domain
                edges: list[Edge] = values(domain) if domain is not None else []
                drafts += [self.draft(carrier, candidate, edge.value, source, edge.limit) for edge in edges]
        return Drafts.unique(carrier, drafts)[:count]


class RandomTwins(TwinArm):
    """Arm TR: random valid values, taking the candidates of a carrier in turn."""

    name = "TR"
    TRIES = 10

    def __init__(self, seed: int) -> None:
        """Seed the draws."""
        self._seed = seed
        self._rng = random.Random(seed)

    def fill(self, carrier: Carrier, count: int) -> list[Twin]:
        """Draw one value per twin. A draw that equals the sent value is drawn again.

        Returns:
            The twins.
        """
        typed = [(candidate, domain) for candidate in carrier.candidates if (domain := candidate.domain) is not None]
        drafts: list[Twin] = []
        for index in range(count * self.TRIES if typed else 0):
            candidate, domain = typed[index % len(typed)]
            draft = self.draft(carrier, candidate, domain.random(self._rng), "random", f"seed {self._seed}")
            drafts = Drafts.unique(carrier, [*drafts, draft])
            if len(drafts) == count:
                break
        return drafts


class GenericTwins(TwinArm):
    """Arm TF: the generic changes of a fuzzing proxy, with no knowledge of limits or of dropped tests.

    The kinds rotate over the candidates in a fixed order: drop, null, swap the type, repeat a text, negate.
    """

    name = "TF"
    KINDS = ("drop", "null", "swap", "repeat", "negate")
    NUMBER = re.compile(r"-?\d+(\.\d+)?")

    def fill(self, carrier: Carrier, count: int) -> list[Twin]:
        """Pair candidates with kinds round after round, so each candidate meets each kind.

        Returns:
            The twins.
        """
        drafts = []
        for turn in range(len(self.KINDS)):
            for index, candidate in enumerate(carrier.candidates):
                kind = self.KINDS[(index + turn) % len(self.KINDS)]
                change = self.change(candidate, kind)
                if change is not None:
                    drafts.append(Twin("", carrier.position, carrier.operation, change, "generic", kind, None))
        return Drafts.unique(carrier, drafts)[:count]

    @classmethod
    def change(cls, candidate: Candidate, kind: str) -> Change | None:
        """Make one generic change, if the kind fits the value.

        Returns:
            The change, or None when it does not fit.
        """
        place, value = candidate.place, candidate.value
        number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        if candidate.text and isinstance(value, str) and (match := cls.NUMBER.fullmatch(value)):
            # JSON refuses a leading zero, as in the zip code 02134, so the text is read as a Python number.
            number = float(value) if match.group(1) else int(value)
        if kind == "drop":
            named = bool(place.path) and isinstance(place.path[-1], str)
            fits = place.location == Place.QUERY or (not candidate.text and named)
            return Change(place, None, remove=True) if fits else None
        if kind == "null":
            return Change(place, None) if not candidate.text and value is not None else None
        if kind == "swap" and candidate.text:
            return Change(place, "x" if number is not None else "1")
        if kind == "swap":
            return Change(place, 1 if isinstance(value, str) else WireText.of(value)) if value is not None else None
        if kind == "repeat":
            return Change(place, value * 1000) if isinstance(value, str) and value and number is None else None
        return Change(place, WireText.of(-number) if candidate.text else -number) if number else None


class Drafts:
    """Rules shared by every arm on the drafts of one carrier."""

    @staticmethod
    def unique(carrier: Carrier, drafts: Iterable[Twin]) -> list[Twin]:
        """Drop a change that sends the carrier's own value or repeats an earlier change.

        Returns:
            The first draft of each change.
        """
        kept: dict[tuple[Place, str, bool, str], Twin] = {}
        for draft in drafts:
            change = draft.change
            candidate = carrier.candidate(change.place)
            if candidate is None or (not change.remove and candidate.same(change.value)):
                continue
            kind = type(change.value).__name__ if not candidate.text else ""
            kept.setdefault((change.place, WireText.of(change.value), change.remove, kind), draft)
        return list(kept.values())


@dataclass(slots=True)
class TwinCap:
    """The most twins per carrier and per test. Every arm uses the same caps."""

    carrier: int = 4
    test: int = 12

    def __post_init__(self) -> None:
        """Refuse a cap below 0, which would cut twins from the end of a test instead.

        Raises:
            ValueError: When a cap is below 0.
        """
        if self.carrier < 0 or self.test < 0:
            raise ValueError(f"A cap cannot be below 0, got {self.carrier} per carrier and {self.test} per test")


@dataclass(slots=True)
class TwinPlan:
    """The twins of one arm, per kept test."""

    arm: str
    seed: int | None
    cap: TwinCap
    kept: list[str]
    twins: dict[str, list[Twin]] = field(default_factory=dict)

    @property
    def size(self) -> int:
        """The number of twins in the plan."""
        return sum(len(twins) for twins in self.twins.values())

    def wire(self, test: str, names: set[str] | None = None) -> WirePlan:
        """Build what the proxy sends for one test. `names` limits it to some twins.

        Returns:
            The plan of extra requests.
        """
        chosen = [twin for twin in self.twins.get(test, []) if names is None or twin.name in names]
        return WirePlan(extras=tuple(Extra(t.position, t.operation, (t.change,), t.name) for t in chosen))

    def to_dict(self) -> dict[str, Any]:
        """Turn the plan into JSON friendly data.

        Returns:
            The plan as a dict.
        """
        twins = {test: [twin.to_dict() for twin in twins] for test, twins in self.twins.items()}
        return {"arm": self.arm, "seed": self.seed, "cap": asdict(self.cap), "kept": self.kept, "twins": twins}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a plan saved by `to_dict`.

        Returns:
            The plan.
        """
        twins = {test: [Twin.from_dict(twin) for twin in rows] for test, rows in raw["twins"].items()}
        return cls(raw["arm"], raw["seed"], TwinCap(**raw["cap"]), raw["kept"], twins)

    def save(self, path: Path) -> str:
        """Write the plan and a `sha256sum` file next to it.

        Returns:
            The hash of the plan file.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(self.to_dict(), indent=1).encode()
        path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        path.with_suffix(".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8")
        return digest

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read a plan written by `save`.

        Returns:
            The plan.
        """
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


class TwinPlanner:
    """Plans every arm from a recording of the full suite, the kept tests and the API description.

    Carriers are the requests of kept tests that passed in Record. Arm T sets how many twins each carrier gets, and
    the control arms get at most that number per carrier.
    """

    SOURCES = ("dropped", "off point", "edge")

    def __init__(self, records: list[RecordedTest], kept: Iterable[str], finder: CarrierFinder, cap: TwinCap) -> None:
        """Find the carriers and match each dropped request to one of them."""
        self._kept = sorted(set(kept))
        self._cap = cap
        passing = {r.test.id for r in records if r.outcome is Outcome.PASSED and not r.errors}
        self.carriers = [
            carrier
            for record in records
            if record.test.id in self._kept and record.test.id in passing
            for carrier in finder.carriers(record)
        ]
        dropped = [record for record in records if record.test.id not in self._kept]
        self._edges = EdgeTwins(self._match(finder, dropped))

    def _match(self, finder: CarrierFinder, dropped: list[RecordedTest]) -> dict[tuple[str, int], list]:
        """Give each dropped request to the carrier of its operation that differs from it in the fewest values.

        Returns:
            The values of the dropped requests per carrier, as place, value and dropped test.
        """
        matched: dict[tuple[str, int], list[tuple[Place, Any, str]]] = {}
        for record in dropped:
            for _, values in finder.requests(record):
                places = values.places()
                same = [carrier for carrier in self.carriers if carrier.operation == values.label]
                if values.operation is None or not same:
                    continue
                carrier = min(same, key=lambda carrier: carrier.differences(places))
                rows = matched.setdefault((carrier.test, carrier.position), [])
                rows += [(place, value, record.test.id) for place, value in places.items()]
        return matched

    def plan(self, arm: str, seed: int = 1) -> TwinPlan:
        """Plan one arm.

        Returns:
            The plan.

        Raises:
            ValueError: If the arm is unknown.
        """
        if arm not in ARMS:
            raise ValueError(f"Unknown arm {arm}. Known arms: {', '.join(ARMS)}")
        counts = self._counts()
        filler: TwinArm = {"T": self._edges, "TR": RandomTwins(seed), "TF": GenericTwins()}[arm]
        plan = TwinPlan(arm, seed if arm == "TR" else None, self._cap, self._kept)
        for carrier in self.carriers:
            count = counts.get((carrier.test, carrier.position), 0)
            drafts = filler.fill(carrier, count) if count else []
            twins = plan.twins.setdefault(carrier.test, [])
            twins += [replace(draft, name=f"{carrier.position}.{index}") for index, draft in enumerate(drafts)]
        plan.twins = {test: twins for test, twins in plan.twins.items() if twins}
        return plan

    def _counts(self) -> dict[tuple[str, int], int]:
        """Cut arm T to the caps. Within a test the twins of an earlier source win, then the earlier request.

        Returns:
            The number of twins per carrier.
        """
        ranked: dict[str, list[tuple[int, int, int]]] = {}
        for carrier in self.carriers:
            drafts = self._edges.fill(carrier, self._cap.carrier)
            for index, draft in enumerate(drafts):
                rank = self.SOURCES.index(draft.source)
                ranked.setdefault(carrier.test, []).append((rank, carrier.position, index))
        counts: dict[tuple[str, int], int] = {}
        for test, rows in ranked.items():
            for _, position, _ in sorted(rows)[: self._cap.test]:
                counts[test, position] = counts.get((test, position), 0) + 1
        return counts
