"""Recorded exchanges that break the API description: a status it does not list, a 2xx it forbids, a wrong answer."""

from collections import defaultdict
from dataclasses import dataclass
from typing import ClassVar, Protocol, Self

from lesstests.http.api import ApiDescription
from lesstests.http.contract import Contract, Sent
from lesstests.http.exchange import Exchange
from lesstests.record.recording import RecordedTest
from lesstests.subject.java import JavaTest, Outcome

type Break = tuple[str, str]


class Rule(Protocol):
    """One way an exchange can break the description of its operation."""

    name: str

    def broken(self, exchange: Exchange, sent: Sent, contract: Contract) -> bool:
        """Check one exchange.

        Returns:
            True when the exchange breaks the rule.
        """
        ...


class UnlistedStatus:
    """The answer has a status that the operation does not list. A `default` answer lists every status."""

    name = "unlisted-status"

    def broken(self, exchange: Exchange, sent: Sent, contract: Contract) -> bool:
        """Look the status up.

        Returns:
            True when no entry covers it.
        """
        return contract.listed(exchange.response.status) is None


class MissingRequired:
    """A 2xx answer to a request that lacks a required parameter. A body parameter counts as one."""

    name = "missing-required"

    def broken(self, exchange: Exchange, sent: Sent, contract: Contract) -> bool:
        """Look for a required parameter the request did not send.

        Returns:
            True when the service accepted the request anyway.
        """
        accepted = 200 <= exchange.response.status < 300
        return accepted and any(p.required and p.values(sent) is None for p in contract.parameters)


class UnlistedValue:
    """A 2xx answer to a request with a parameter value or a JSON body value outside its listed set."""

    name = "unlisted-value"

    def broken(self, exchange: Exchange, sent: Sent, contract: Contract) -> bool:
        """Compare every sent value that has a list with that list.

        Returns:
            True when the service accepted a value the description does not list.
        """
        if not 200 <= exchange.response.status < 300:
            return False
        for parameter in contract.parameters:
            if parameter.listed and any(value not in parameter.listed for value in parameter.values(sent) or []):
                return True
        return sent.body is not None and "listed" in contract.schemas.faults(sent.body, contract.body)


class MissingKey:
    """A 2xx answer to a request that carries none of the security keys the operation requires."""

    name = "missing-key"

    def broken(self, exchange: Exchange, sent: Sent, contract: Contract) -> bool:
        """Check every allowed set of keys.

        Returns:
            True when the service accepted a request without a full set.
        """
        accepted = 200 <= exchange.response.status < 300
        return accepted and bool(contract.keys) and not any(all(key.sent(sent) for key in alt) for alt in contract.keys)


class AnswerSchema:
    """The answer body breaks the schema its status has in the description.

    A JSON body is checked as JSON and a text body as one string. An empty body, an XML body and a JSON body that
    does not parse are not checked.
    """

    name = "answer-schema"

    def broken(self, exchange: Exchange, sent: Sent, contract: Contract) -> bool:
        """Check the body against the schema of its status.

        Returns:
            True when the body breaks it.
        """
        response = exchange.response
        entry = contract.listed(response.status)
        schema = contract.answers.get(entry) if entry else None
        kind = (response.headers.get("Content-Type") or "").lower()
        if schema is None or not response.body.data or "xml" in kind:
            return False
        if kind.startswith("text/") and "json" not in kind:
            body = response.body.data.decode("utf-8", "replace")
        else:
            body = response.body.json(response.headers)
            if body is None:
                return False
        return next(contract.schemas.faults(body, schema), None) is not None


class SpecChecker:
    """Checks recorded exchanges against the description, with every rule."""

    RULES: ClassVar[tuple[Rule, ...]] = (
        UnlistedStatus(),
        MissingRequired(),
        UnlistedValue(),
        MissingKey(),
        AnswerSchema(),
    )

    def __init__(self, api: ApiDescription) -> None:
        """Keep the description."""
        self._api = api

    def breaks(self, exchange: Exchange) -> list[Break]:
        """Check one exchange. A request no operation matches breaks nothing.

        Returns:
            The operation and the name of every rule the exchange breaks.
        """
        request = exchange.request
        operation = self._api.match(request.method, request.target)
        if operation is None:
            return []
        sent = Sent.of(request, operation.path, self._api.path_of(request.target))
        return [(operation.name, rule.name) for rule in self.RULES if rule.broken(exchange, sent, operation.contract)]


@dataclass(frozen=True, slots=True)
class SpecBreaks:
    """The breaks each test of a recording shows, and which tests are red."""

    found: dict[JavaTest, frozenset[Break]]
    red: frozenset[JavaTest]

    @classmethod
    def of(cls, records: list[RecordedTest], api: ApiDescription) -> Self:
        """Check every exchange of every test.

        Returns:
            The breaks per test.
        """
        checker = SpecChecker(api)
        found = {
            record.test: frozenset(item for exchange in record.exchanges for item in checker.breaks(exchange))
            for record in records
        }
        return cls(found, frozenset(record.test for record in records if record.outcome is not Outcome.PASSED))

    def flagged(self) -> dict[str, dict[str, int]]:
        """Count the tests that break each rule at least once, red and green apart.

        Returns:
            Per rule, the red and the green tests it flags. A rule that flags nothing still has a row.
        """
        counts = {rule.name: {"red": 0, "green": 0} for rule in SpecChecker.RULES}
        per_rule: dict[str, set[JavaTest]] = defaultdict(set)
        for test, breaks in self.found.items():
            for _, rule in breaks:
                per_rule[rule].add(test)
        for rule, tests in per_rule.items():
            counts[rule] = {"red": len(tests & self.red), "green": len(tests - self.red)}
        return counts
