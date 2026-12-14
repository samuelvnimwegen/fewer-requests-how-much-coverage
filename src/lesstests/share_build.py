"""Build the accepted forest in one go: Record, Share and the tool's own repair loop on one started service."""

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from lesstests.share import Share, Trace
from lesstests.share_replay import Repair, Replay


@dataclass(slots=True)
class Build:
    """Record every test alone, plan the forest and repair it by whole forest replays until it holds.

    Record here is the replay of every test alone after its own reset, with the assertion marker. Like the tool's
    Record, a skipped test runs again at once after a fresh reset, at most redo_skipped more times, before the next
    test, and its last run counts.
    """

    replay: Replay
    out: Path
    redo_skipped: int = 0
    rounds: list = field(default_factory=list)
    redone: dict = field(default_factory=dict)
    costs: dict = field(default_factory=dict)

    def _run(self, trees, name, redo_skipped=0):
        folder = self.out / name
        folder.mkdir(parents=True)
        cost = self.replay.replay(trees, folder, redo_skipped) if redo_skipped else self.replay.replay(trees, folder)
        self.costs[name] = cost
        (folder / "trees.json").write_text(json.dumps(trees))
        (folder / "cost.json").write_text(json.dumps(cost))
        return {f.stem: json.loads(f.read_text()) for f in (folder / "tests").glob("*.json")}

    def accepted(self, trees):
        """Count what the accepted forest's own round did: its share of the proxy counters and its cached calls.

        The proxy counters run on across replays, so the round's share is its cost minus the cost before it.

        Returns:
            The round's name, counter deltas and cached calls by method and path.

        Raises:
            ValueError: When the last round did not run the accepted forest.
        """
        names = list(self.costs)
        name = f"round{len(self.rounds)}"
        if json.loads((self.out / name / "trees.json").read_text()) != trees:
            raise ValueError("The last round did not run the accepted forest")
        before = self.costs[names[names.index(name) - 1]] if names.index(name) else {}
        result = {"name": name, "resets": self.costs[name].get("resets", 0)}
        for key in ("forwarded", "hits", "mismatches"):
            result[key] = self.costs[name].get(key, 0) - before.get(key, 0)
        cached = Counter()
        for path in (self.out / name / "tests").glob("*.json"):
            record = json.loads(path.read_text())
            calls = Counter(self.call(x) for x in record["exchanges"])
            cached += calls - Counter(self.call(x) for x in record["forwarded_exchanges"])
        result["cached_calls"] = dict(sorted(cached.items()))
        return result

    @staticmethod
    def call(exchange):
        """Name a call by its method and path without the query.

        Returns:
            For example "GET /createdb".
        """
        return f"{exchange['request']['method']} {exchange['request']['target'].split('?')[0]}"

    def run(self, tests):
        """Build the forest for the given tests on a started service.

        Returns:
            The accepted forest, the moved tests, the differences left on lone tests and the count of rounds.
        """
        singletons = [{"members": [{"test": t, "prefix_nodes": []}]} for t in tests]
        baseline = self._run(singletons, "record", self.redo_skipped)
        self.redone.update(self.costs["record"].get("redone", {}))
        plan = Share.plan([Trace.read(baseline[t], True, False) for t in tests])

        def run(trees):
            self.rounds.append(len(trees))
            return self._run(trees, f"round{len(self.rounds)}")

        def repeat(test):
            return self._run([{"members": [{"test": test, "prefix_nodes": []}]}], f"repeat-{test}")[test]

        trees, removed, differences = Repair.validate(plan["trees"], baseline, run, repeat)
        result = {
            "trees": trees,
            "moved": sorted(removed),
            "lone_differences": sorted(differences),
            "rounds": len(self.rounds),
            "redone": self.redone,
            "accepted_round": self.accepted(trees),
            "planned": {k: v for k, v in plan.items() if k != "trees"},
        }
        (self.out / "forest.json").write_text(json.dumps(result, indent=1))
        return result
