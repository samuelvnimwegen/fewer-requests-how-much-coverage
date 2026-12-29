"""Checks that the picked tests pass on their own, and adds back the tests they lean on."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

type RedTests = Callable[[Sequence[str]], list[str]]


@dataclass(slots=True)
class PickRepair:
    """Adds dropped tests back until every picked test passes.

    A picked test can lean on data that a dropped test left behind. Only tests that ran earlier can do that.
    `red_tests` runs a list of tests and gives back the ones that did not pass.
    """

    order: Sequence[str]
    red_tests: RedTests
    added: dict[str, list[str]] = field(default_factory=dict)
    unrepaired: list[str] = field(default_factory=list)
    runs: int = 0
    _known: dict[tuple[str, ...], list[str]] = field(default_factory=dict)

    def repair(self, kept: Sequence[str]) -> list[str]:
        """Run the pick and add tests until nothing that can be repaired is red.

        Returns:
            The repaired pick, in run order.

        Raises:
            ValueError: If a picked test is not in the run order.
        """
        if unknown := set(kept) - set(self.order):
            raise ValueError(f"{min(unknown)} did not pass in this recording, so it cannot be in the pick.")
        chosen = set(kept)
        while red := [test for test in self._red(chosen) if test not in self.unrepaired]:
            needed = self._needed(red[0], chosen)
            if needed is None:
                self.unrepaired.append(red[0])
            else:
                self.added[red[0]] = needed
                chosen.update(needed)
        return self._ordered(chosen)

    def _needed(self, red: str, chosen: set[str]) -> list[str] | None:
        """Search by halves for the earlier tests that make one test pass.

        Returns:
            The tests to add, or None when even all of them do not help.
        """
        earlier = [test for test in self.order[: self.order.index(red)] if test not in chosen]
        if not earlier or red in self._red(chosen | set(earlier)):
            return None
        needed: list[str] = []

        # The first `low` tests are too few and the first `high` are enough, so test number `high` is needed.
        while not needed or red in self._red(chosen | set(needed)):
            low, high = 0, len(earlier)
            while high - low > 1:
                middle = (low + high) // 2
                if red in self._red(chosen | set(needed) | set(earlier[:middle])):
                    low = middle
                else:
                    high = middle
            if not high:
                return None
            needed.append(earlier[high - 1])
            earlier = earlier[: high - 1]
        return self._ordered(needed)

    def _red(self, tests: set[str]) -> list[str]:
        names = tuple(self._ordered(tests))
        if names not in self._known:
            self.runs += 1
            self._known[names] = self.red_tests(names)
        return self._known[names]

    def _ordered(self, tests: set[str] | list[str]) -> list[str]:
        wanted = set(tests)
        return [test for test in self.order if test in wanted]
