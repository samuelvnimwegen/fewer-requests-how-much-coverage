"""Run an offline setup plan through the Java recorder's local proxy."""

import json
from pathlib import Path

from lesstests.record.recording import RecordedTest
from lesstests.subject.java import JavaTest


class Replay:
    """Replay original invocations and retain every exchange, check and transport failure."""

    def __init__(self, service, proxy, runner, checks: Path):
        """Connect the test runner to its local service and checked proxy."""
        self.service = service
        self.proxy = proxy
        self.runner = runner
        self.checks = checks

    def run(self, trees, out):
        """Reset for each tree and execute its invocations in the planned order.

        Returns:
            Physical request and reset counts and the number of cache hits.

        Raises:
            RuntimeError: When the proxy or JVM records an infrastructure failure.
        """
        records = out / "tests"
        records.mkdir()
        with self.proxy:
            try:
                self.service.start()
                for tree in trees:
                    self.service.reset()
                    self.proxy.cache.begin_tree()
                    for row in tree["members"]:
                        self.proxy.cache.begin_test(row["prefix_nodes"])
                        self.checks.unlink(missing_ok=True)
                        test = JavaTest.from_id(row["test"])
                        result = self.runner.run(test)
                        exchanges, errors = self.proxy.log.take()
                        entry = RecordedTest(test, result.outcome, result.seconds, exchanges, errors).to_dict()
                        entry["checks"] = self.checks.read_text().splitlines() if self.checks.exists() else []
                        entry["timed_out"] = result.exit_code is None
                        (records / (test.id + ".json")).write_text(json.dumps(entry))
                        if errors or entry["timed_out"]:
                            raise RuntimeError(f"Transport or JVM failure in {test.id}")
            finally:
                self.service.stop()
        cache = self.proxy.cache
        return dict(resets=len(trees), forwarded=cache.forwarded, hits=cache.hits, mismatches=cache.mismatches)
