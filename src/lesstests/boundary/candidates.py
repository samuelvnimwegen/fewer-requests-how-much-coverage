"""Finds the candidate values of a recorded test: the request values the test made up itself."""

import re
from dataclasses import dataclass, field
from typing import Any

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.api_traffic.parameter_constraints import ApiLimits, Limits
from lesstests.api_traffic.request_response import Exchange
from lesstests.boundary.values import ValueDomain
from lesstests.faults.fault_discovery import JsonDocument
from lesstests.record.recorded_test import RecordedTest
from lesstests.wire.plan import Change, Edit, Place, WirePlan
from lesstests.wire.rewrite import RequestValues, WireText


@dataclass(frozen=True, slots=True)
class Candidate:
    """One made up value in a request of a test, with the type and limits the tool tries new values from."""

    test: str
    position: int
    operation: str
    place: Place
    own: Any
    domain: ValueDomain

    @property
    def id(self) -> str:
        """A name for reports and seeds, like `suite.Pet.getPet#0:path:petId`."""
        parts = (str(key).replace("~", "~0").replace("/", "~1") for key in self.place.path)
        return f"{self.test}#{self.position}:{self.place.location}:{'/'.join(parts)}"

    def edit(self, value: Any) -> Edit:
        """Plan this value in place of the test's own.

        Returns:
            The edit.
        """
        return Edit(self.position, self.operation, Change(self.place, value))

    def plan(self, value: Any, two_way: bool) -> WirePlan:
        """Plan a run of the test with only this value changed.

        Returns:
            The plan.
        """
        return WirePlan((self.edit(value),), two_way)


class EarlierAnswers:
    """The values the answers of one test held so far. A request value among them is not made up by the test.

    The match is on the whole value: a leaf of a JSON answer, or a word of another answer.
    """

    _WORD = re.compile(r"[\w@.+-]+")

    def __init__(self) -> None:
        """Start without answers."""
        self._texts: set[str] = set()

    def add(self, exchange: Exchange) -> None:
        """Remember the values of one more answer."""
        document = JsonDocument.read(exchange)
        if document is None:
            self._texts.update(self._WORD.findall(exchange.response.body.data.decode("utf-8", errors="ignore")))
            return
        leaves = (item.value for item in document.locations if not isinstance(item.value, (dict, list)))
        self._texts.update(WireText.of(value) for value in leaves if value is not None)

    def holds(self, value: Any) -> bool:
        """Check a request value against the answers.

        Returns:
            True when an earlier answer held exactly this value.
        """
        return WireText.of(value) in self._texts


@dataclass(slots=True)
class Candidates:
    """The candidates of some tests, and how many values were left out for each reason."""

    found: list[Candidate] = field(default_factory=list)
    from_answers: int = 0
    without_type: int = 0
    past_list_items: int = 0


class CandidateFinder:
    """Lists the candidate values of recorded tests.

    A candidate is a query value, a path value that fills a name of the route, or a leaf of a JSON body, that no
    earlier answer of the same test held. `list_items` caps how many items of each JSON list give candidates.
    """

    def __init__(self, api: ApiDescription, limits: ApiLimits, list_items: int | None = None) -> None:
        """Keep the API description, its limits and the cap."""
        self._api = api
        self._limits = limits
        self._list_items = list_items

    def find(self, records: list[RecordedTest]) -> Candidates:
        """List the candidates of every request of these tests.

        Returns:
            The candidates in the order of the tests, and the counts of what was left out.
        """
        result = Candidates()
        for record in records:
            answers = EarlierAnswers()
            for position, exchange in enumerate(record.exchanges):
                values = RequestValues.of(exchange.request, self._api)
                for place, own in values.places().items():
                    self._add(result, record.test.id, position, values, place, own, answers)
                answers.add(exchange)
        return result

    def _add(
        self,
        result: Candidates,
        test: str,
        position: int,
        values: RequestValues,
        place: Place,
        own: Any,
        answers: EarlierAnswers,
    ) -> None:
        body = place.location == Place.BODY
        domain = ValueDomain.of(own, self._limits_of(values, place), text=not body)
        cap = self._list_items
        if domain is None:
            result.without_type += 1
        elif answers.holds(own):
            result.from_answers += 1
        elif cap is not None and body and any(isinstance(key, int) and key >= cap for key in place.path):
            result.past_list_items += 1
        else:
            result.found.append(Candidate(test, position, values.label, place, own, domain))

    def _limits_of(self, values: RequestValues, place: Place) -> Limits | None:
        if values.operation is None:
            return None
        if place.location == Place.BODY:
            return self._limits.field(values.operation, place.path, on_wire=True)
        return self._limits.parameter(values.operation, place.location, str(place.path[0]), on_wire=True)
