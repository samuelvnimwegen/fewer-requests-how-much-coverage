"""What one test did when it ran alone."""

from dataclasses import dataclass, field
from typing import Any, Self

from lesstests.api_traffic.request_response import Exchange
from lesstests.subject.java import JavaTest, Outcome


@dataclass(slots=True)
class RecordedTest:
    """What one test did when it ran alone: its outcome and every exchange it caused."""

    test: JavaTest
    outcome: Outcome
    seconds: float
    exchanges: list[Exchange] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def requests(self) -> int:
        """The number of requests that reached the service."""
        return len(self.exchanges)

    def to_dict(self) -> dict[str, Any]:
        """Turn the record into JSON friendly data.

        Returns:
            The record as a dict.
        """
        return {
            "test": self.test.id,
            "outcome": self.outcome.value,
            "seconds": round(self.seconds, 3),
            "exchanges": [exchange.to_dict() for exchange in self.exchanges],
            "errors": self.errors,
            **({"reason": self.reason} if self.reason else {}),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a record saved by `to_dict`.

        Returns:
            The record.

        Raises:
            ValueError: If an exchange is broken, naming its index.
        """
        exchanges = []
        for index, exchange in enumerate(raw["exchanges"]):
            try:
                exchanges.append(Exchange.from_dict(exchange))
            except ValueError as error:
                raise ValueError(f"exchange {index}: {error}") from error
        return cls(
            JavaTest.from_id(raw["test"]),
            Outcome(raw["outcome"]),
            raw["seconds"],
            exchanges,
            list(raw["errors"]),
            raw.get("reason", ""),
        )
