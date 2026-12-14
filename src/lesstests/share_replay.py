"""Run an offline setup plan through the Java recorder's local proxy."""

import json
import time
from pathlib import Path

from lesstests.record.recording import RecordedTest
from lesstests.subject.java import JavaTest, Outcome


class Replay:
    """Replay original invocations and retain every exchange, check and transport failure."""

    def __init__(self, service, proxy, runner, checks: Path):
        """Connect the test runner to its local service and checked proxy."""
        self.service = service
        self.proxy = proxy
        self.runner = runner
        self.checks = checks

    def run(self, trees, out):
        """Start the service, replay the trees and remove the service.

        Returns:
            Physical request and reset counts and the number of cache hits.
        """
        with self.proxy:
            try:
                self.service.start()
                return self.replay(trees, out)
            finally:
                self.service.stop()

    def replay(self, trees, out, redo_skipped=0):
        """Reset for each tree and execute its invocations in the planned order, on a started service and proxy.

        Args:
            trees: The forest in execution order.
            out: The folder that gets one record per test.
            redo_skipped: How often a skipped lone test runs again at once after a reset, as Record does.

        Returns:
            Physical request and reset counts, redo resets included, the tree count and the number of cache hits.

        Raises:
            RuntimeError: When the proxy or JVM records an infrastructure failure, or a test has no report.
            ValueError: When a test appears more than once in the forest.
        """
        names = [row["test"] for tree in trees for row in tree["members"]]
        if len(names) != len(set(names)):
            raise ValueError("A test appears more than once in the forest")
        records = out / "tests"
        records.mkdir()
        durations, redone = [], {}
        for tree in trees:
            self.service.reset()
            self.proxy.cache.begin_tree()
            started = time.monotonic()
            for row in tree["members"]:
                self.proxy.cache.begin_test(row["prefix_nodes"])
                self.checks.unlink(missing_ok=True)
                test = JavaTest.from_id(row["test"])
                result = self.runner.run(test)
                exchanges, errors = self.proxy.log.take()
                # Record runs a skipped lone test again at once after a reset, and keeps the last run.
                for attempt in range(1, redo_skipped + 1):
                    if len(tree["members"]) > 1 or result.outcome != Outcome.SKIPPED or errors:
                        break
                    redone[test.id] = attempt
                    self.service.reset()
                    self.proxy.cache.begin_tree()
                    self.proxy.cache.begin_test(row["prefix_nodes"])
                    self.checks.unlink(missing_ok=True)
                    result = self.runner.run(test)
                    exchanges, errors = self.proxy.log.take()
                entry = RecordedTest(test, result.outcome, result.seconds, exchanges, errors).to_dict()
                entry["checks"] = self.checks.read_text().splitlines() if self.checks.exists() else []
                entry["forwarded_exchanges"] = [x.to_dict() for x in self.proxy.cache.live]
                entry["timed_out"] = result.exit_code is None
                (records / (test.id + ".json")).write_text(json.dumps(entry))
                if errors or entry["timed_out"]:
                    raise RuntimeError(f"Transport or JVM failure in {test.id}")
                # The launcher gives an error when the report or the test is missing, so the test never ran.
                if result.outcome == Outcome.ERROR:
                    raise RuntimeError(f"No test report for {test.id}")
            durations.append({"members": len(tree["members"]), "seconds": time.monotonic() - started})
        cache = self.proxy.cache
        return dict(
            resets=len(trees) + sum(redone.values()),
            trees=len(trees),
            forwarded=cache.forwarded,
            hits=cache.hits,
            mismatches=cache.mismatches,
            group_durations=durations,
            redone=redone,
        )


class Repair:
    """Move changed members to their own reset and repeat until the retained trees pass."""

    @classmethod
    def validate(cls, trees, baseline, run, repeat):
        """Check each replay against the isolated recording and an independent noise control.

        Args:
            trees: The planner's trees in execution order.
            baseline: Original instrumented records keyed by invocation.
            run: Execute a forest and return the instrumented records keyed by invocation.
            repeat: Run one original test alone and return its instrumented record.

        Returns:
            The final forest, reasons for moved tests and unresolved differences from singleton tests.

        Raises:
            ValueError: When any expected observation or its assertion evidence is missing.
        """
        from lesstests.share_compare import Observations

        controls = {}
        removed = {}
        while True:
            observed = run(trees)
            if set(observed) != set(baseline):
                raise ValueError("Replay invocation set differs from Record")
            differences = {}
            for name, reference in baseline.items():
                current = observed[name]
                if "checks" not in reference or "checks" not in current:
                    raise ValueError(f"Missing assertion evidence for {name}")
                delta = Observations.differences(reference, current)
                if delta["changed"]:
                    if name not in controls:
                        controls[name] = repeat(name)
                    delta = Observations.differences(reference, current, controls[name])
                if delta["changed"]:
                    differences[name] = delta["changed"]
            repaired = []
            moved = []
            for tree in trees:
                members = tree["members"]
                keep = []
                for member in members:
                    name = member["test"]
                    if len(members) > 1 and name in differences:
                        removed[name] = differences[name]
                        moved.append({"members": [{"test": name, "prefix_nodes": []}]})
                    else:
                        keep.append(member)
                if keep:
                    repaired.append({**tree, "members": keep})
            if not moved:
                return trees, removed, differences
            trees = repaired + moved
