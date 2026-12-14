"""Build the accepted forest in one go: Record, Share and the tool's own repair loop on one started service."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from lesstests.share import Share, Trace
from lesstests.share_replay import Repair, Replay


@dataclass(slots=True)
class Build:
    """Record every test alone, plan the forest and repair it by whole forest replays until it holds.

    Record here is the replay of every test alone after its own reset, with the assertion marker. Like the tool's
    Record, a skipped test runs again after a fresh reset, at most redo_skipped more times, and its last run counts.
    """

    replay: Replay
    out: Path
    redo_skipped: int = 0
    rounds: list = field(default_factory=list)
    redone: dict = field(default_factory=dict)

    def _run(self, trees, name):
        folder = self.out / name
        folder.mkdir(parents=True)
        cost = self.replay.replay(trees, folder)
        (folder / "trees.json").write_text(json.dumps(trees))
        (folder / "cost.json").write_text(json.dumps(cost))
        return {f.stem: json.loads(f.read_text()) for f in (folder / "tests").glob("*.json")}

    def run(self, tests):
        """Build the forest for the given tests on a started service.

        Returns:
            The accepted forest, the moved tests, the differences left on lone tests and the count of rounds.
        """
        baseline = self._run([{"members": [{"test": t, "prefix_nodes": []}]} for t in tests], "record")
        for test in tests:
            for attempt in range(1, self.redo_skipped + 1):
                if baseline[test]["outcome"] != "skipped":
                    break
                self.redone[test] = attempt
                baseline[test] = self._run(
                    [{"members": [{"test": test, "prefix_nodes": []}]}], f"redo{attempt}-{test}"
                )[test]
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
            "planned": {k: v for k, v in plan.items() if k != "trees"},
        }
        (self.out / "forest.json").write_text(json.dumps(result, indent=1))
        return result
