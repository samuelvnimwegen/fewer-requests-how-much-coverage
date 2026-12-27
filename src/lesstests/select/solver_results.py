"""What a selection program returns, and the errors when it finds no suite."""

from dataclasses import dataclass


class BudgetTooSmallError(ValueError):
    """The tests or items that must stay need more tests than the budget allows."""


class CoverTimeoutError(RuntimeError):
    """The solver ran out of time without finding a cover."""


@dataclass(frozen=True, slots=True)
class CoverSolution[T]:
    """A cover with a lower bound when the solver timed out before finishing both objectives."""

    tests: list[T]
    lower_bound: int | None = None
