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

    def __init__(
        self, plan: list[str], scope: Mapping[str, str], kept: Iterable[str], run: Run, *, file_first: bool = False
    ) -> None:
        """Keep the plan order, the scope of each test, the kept tests and the run function."""
        self.plan = plan
        self.scope = scope
        self.kept = set(kept)
        self.run = run
        self.file_first = file_first
        self.repairs: list[Repair] = []
        self._position = {test: number for number, test in enumerate(plan)}
        self._grown: set[str] = set()
        self._protected: set[str] = set()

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

    def _trial(self, red: str, added: list[str], repair: Repair) -> set[str] | None:
        """Run the scope and count only runs that started.

        Returns:
            Failures among the added and previously passing tests, or None if the target did not pass.
        """
        result = self.run(self.scope_list(red, added))
        repair.runs += 1
        if result is None or red in result:
            return None
        return result.intersection(self._protected.union(added))

    def green(self, red: str, added: Iterable[str], repair: Repair) -> bool:
        """Check the target and every test added to fix it.

        Returns:
            True if all of them passed. Other kept tests may still need their own repair.
        """
        return self._trial(red, list(added), repair) == set()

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
        """Try smaller sets after the target passes, keeping only sets that also preserve the other tests.

        Every smaller set that works is noted on the repair at once, so running out of runs loses nothing.

        Returns:
            The smallest working set found, or an empty list if no trial worked.
        """
        original = frozenset(items)
        seen: dict[tuple[bool, frozenset[str]], bool] = {}

        def works(subset: list[str]) -> bool:
            # For a trial leaving out just one test, remember that test instead of the whole remaining suite.
            chosen = frozenset(subset)
            omitted = len(chosen) > len(original) // 2
            key = (omitted, original - chosen if omitted else chosen)
            if key not in seen:
                seen[key] = self.green(red, subset, repair)
            return seen[key]

        parts = 2
        while len(items) >= 2:
            cut = self.split(items, parts)
            smaller = next((part for part in cut if works(part)), None)
            if smaller is not None:
                items, parts = smaller, 2
                repair.repaired, repair.added = True, list(items)
                continue
            if parts > 2:
                rests = ([test for test in items if test not in part] for part in map(set, cut))
                rest = next((rest for rest in rests if works(rest)), None)
                if rest is not None:
                    items, parts = rest, max(parts - 1, 2)
                    repair.repaired, repair.added = True, list(items)
                    continue
            if parts >= len(items):
                break
            parts = min(len(items), 2 * parts)
        return repair.added

    @staticmethod
    def _source(test: str) -> str:
        """Identify a file or class without interpreting a parameter as part of its name.

        Returns:
            The shared part of a recognised id, or an empty string.
        """
        file, separator, _ = test.partition("::")
        if separator and file.endswith(".py"):
            return file
        owner, _, name = test.partition("#")
        if not name or owner in {"go", "postman"}:
            return ""
        if owner in {"jest", "vitest", "mocha", "playwright", "node"}:
            return test.partition("/")[0]
        if owner == "rspec":
            return test.partition(".rb[")[0]
        return owner

    def _restore(self, red: str, repair: Repair) -> None:
        """Try nearby candidates first and widen the search if they do not work."""
        added = repair.candidates
        if self.file_first and (source := self._source(red)):
            local = [test for test in added if self._source(test) == source]
            # Keep the entire pick in this trial so dependencies across files still matter.
            if local and len(local) < len(added) and self.green(red, local, repair):
                repair.repaired, repair.added = True, local
                self.shrink(red, local, repair)
                return
        failed = self._trial(red, added, repair)
        if failed is None:
            return
        if failed:
            # Several failing candidates may lie in different halves. Try dropping them together first.
            rest = [test for test in added if test not in failed]
            if rest and rest != added and self.green(red, rest, repair):
                added, failed = rest, set()
        if not failed:
            repair.repaired, repair.added = True, list(added)
        # Even when the full set breaks another test, a smaller set can work.
        self.shrink(red, added, repair)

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
            elif repair.candidates:
                self._restore(red, repair)
        except OutOfRuns:
            repair.finished = False
        if repair.repaired:
            self._protected.update([red, *repair.added])
        if repair.added:
            self.kept.update(repair.added)
            self._grown.add(self.scope[red])
        self.repairs.append(repair)
        return repair

    def find_report(self) -> Repair:
        """Add dropped tests back until the kept list gives a usable report, whichever test ended the run.

        Returns:
            The smallest set of dropped tests found. The kept tests themselves can still be red.
        """
        # The empty name stands for the whole list. It is never red and has every dropped test as a candidate.
        repair = Repair("", [test for test in self.plan if test not in self.kept])
        try:
            if repair.candidates:
                self._restore(repair.test, repair)
        except OutOfRuns:
            repair.finished = False
        self.kept.update(repair.added)
        return repair

    def repair_all(self, reds: Iterable[str], *, flaky: Iterable[str] = ()) -> list[Repair]:
        """Repair every red test in plan order without letting known intermittent failures veto a trial.

        Returns:
            One outcome per red test.
        """
        ordered = sorted(reds, key=self._position.__getitem__)
        self._protected.update(self.kept.difference(ordered, flaky))
        return [self.repair(red) for red in ordered]

    def repaired_list(self) -> list[str]:
        """List the kept tests with every added test.

        Returns:
            The repaired list, in plan order.
        """
        return [test for test in self.plan if test in self.kept]
