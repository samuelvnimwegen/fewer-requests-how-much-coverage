"""The loop that adds dropped tests back until a red kept test is green again."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

type Run = Callable[[list[str]], set[str] | None]


class OutOfRuns(Exception):  # noqa: N818
    """Raised by a run function when no new run may start."""


@dataclass(slots=True)
class Repair:
    """What the loop did for one red test."""

    test: str
    candidates: list[str]
    added: list[str] = field(default_factory=list)
    repaired: bool = False
    finished: bool = True
    runs: int = 0


class RepairLoop:
    """Adds back the dropped tests that ran before a red test, then shrinks them by halves.

    A scope names the tests that share one server. Only a dropped test of the same scope that ran earlier can
    have left the state a kept test needs, so those are the candidates. The run function gets a list in plan
    order and gives back its red tests, or None for a run that gave no usable result.
    """

    def __init__(self, plan: list[str], scope: Mapping[str, str], kept: Iterable[str], run: Run) -> None:
        """Keep the plan order, the scope of each test, the kept tests and the run function."""
        self.plan = plan
        self.scope = scope
        self.kept = set(kept)
        self.run = run
        self.repairs: list[Repair] = []
        self._position = {test: number for number, test in enumerate(plan)}
        self._grown: set[str] = set()

    def candidates(self, red: str) -> list[str]:
        """List the dropped tests that run before the red test in its scope.

        Returns:
            The candidates in plan order.
        """
        before = self.plan[: self._position[red]]
        return [test for test in before if test not in self.kept and self.scope[test] == self.scope[red]]

    def scope_list(self, red: str, added: Iterable[str]) -> list[str]:
        """List the kept and added tests of the red test's scope.

        Returns:
            The tests to run, in plan order.
        """
        wanted = self.kept | set(added)
        return [test for test in self.plan if test in wanted and self.scope[test] == self.scope[red]]

    def green(self, red: str, added: Iterable[str], repair: Repair) -> bool:
        """Run the scope with some tests added. A run with no usable result counts as red.

        Returns:
            True when the red test passed.
        """
        repair.runs += 1
        result = self.run(self.scope_list(red, added))
        return result is not None and red not in result

    @staticmethod
    def split(items: list[str], parts: int) -> list[list[str]]:
        """Cut a list into parts of near equal size.

        Returns:
            The nonempty parts, in order.
        """
        size, extra = divmod(len(items), parts)
        cut, start = [], 0
        for number in range(parts):
            end = start + size + (number < extra)
            cut.append(items[start:end])
            start = end
        return [part for part in cut if part]

    def shrink(self, red: str, items: list[str], repair: Repair) -> list[str]:
        """Shrink a set that works until no part of it and no rest of it still works (delta debugging).

        Every smaller set that works is noted on the repair at once, so running out of runs loses nothing.

        Returns:
            Added tests that keep the red test green.
        """
        seen: dict[frozenset[str], bool] = {}

        def works(subset: list[str]) -> bool:
            key = frozenset(subset)
            if key not in seen:
                seen[key] = self.green(red, subset, repair)
            return seen[key]

        parts = 2
        while len(items) >= 2:
            cut = self.split(items, parts)
            smaller = next((part for part in cut if works(part)), None)
            if smaller is not None:
                items, parts = smaller, 2
                repair.added = list(items)
                continue
            if parts > 2:
                rests = ([test for test in items if test not in part] for part in cut)
                rest = next((rest for rest in rests if works(rest)), None)
                if rest is not None:
                    items, parts = rest, max(parts - 1, 2)
                    repair.added = list(items)
                    continue
            if parts >= len(items):
                break
            parts = min(len(items), 2 * parts)
        return items

    def repair(self, red: str) -> Repair:
        """Repair one red test and keep the tests it needed.

        Returns:
            The outcome for this test. Out of runs, it is unfinished and keeps the smallest set that worked.
        """
        repair = Repair(red, self.candidates(red))
        try:
            # An earlier repair in this scope may have fixed this test too, so look before adding more.
            if self.scope[red] in self._grown and self.green(red, [], repair):
                repair.repaired = True
            elif repair.candidates and self.green(red, repair.candidates, repair):
                repair.repaired, repair.added = True, list(repair.candidates)
                repair.added = self.shrink(red, list(repair.candidates), repair)
        except OutOfRuns:
            repair.finished = False
        if repair.added:
            self.kept.update(repair.added)
            self._grown.add(self.scope[red])
        self.repairs.append(repair)
        return repair

    def repair_all(self, reds: Iterable[str]) -> list[Repair]:
        """Repair every red test, in plan order.

        Returns:
            One outcome per red test.
        """
        return [self.repair(red) for red in sorted(reds, key=self._position.__getitem__)]

    def repaired_list(self) -> list[str]:
        """List the kept tests with every added test.

        Returns:
            The repaired list, in plan order.
        """
        return [test for test in self.plan if test in self.kept]
