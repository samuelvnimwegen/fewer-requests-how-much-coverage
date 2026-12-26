"""Run Behave scenarios with their original environment hooks and exact source lines."""

import os
import re
from collections.abc import Callable
from importlib import import_module
from typing import Any
from urllib.parse import quote

from lesstests.suite.serial_cases import SerialCases

RUNNER = "behave.runner:Runner"


class BehaveCases(SerialCases):
    """Run Behave serially, with one id per scenario or example row."""

    def __init__(self, port: int | None, selected: list[str] | None) -> None:
        """Distinguish retries of one scenario from repeated source locations."""
        super().__init__(port, selected)
        self.locations: dict[str, Any] = {}

    @staticmethod
    def title(case: Any) -> str:
        """Tell a scenario or example row from another one that later stands on the same line.

        Returns:
            The name and the cells of its row on one line.
        """
        cells = case._row.cells if case._row else ()
        return re.sub(r"[\s\x00-\x1f\x7f-\x9f]+", " ", " | ".join([case.name, *cells])).strip()

    def attempt(self, case: Any, runner: Any, run: Callable[..., bool]) -> bool:
        """Wrap the original scenario including tag hooks and context cleanup.

        Returns:
            The failure flag expected by Behave and its retry helper.

        Raises:
            ValueError: If different cases have the same location.
        """
        path = quote(os.path.relpath(case.filename), safe="/ ")
        place = f"behave/{path}#{case.line}"

        # Lists from before the titles hold the place alone.
        test = place if place in self.wanted else f"{place} {self.title(case)}".rstrip()
        if self.selected is not None and test not in self.wanted:
            case.mark_skipped()
        if not case.should_run(runner.config):
            return run(case, runner)
        if self.locations.setdefault(place, case) is not case:
            raise ValueError("Duplicate Behave scenario location. Give each feature only once.")
        self.mark(test, "start")
        outcome = "failed"
        try:
            failed = run(case, runner)
            if not failed:
                outcome = "passed" if case.status.name == "passed" else "skipped"
            return failed
        finally:
            self.mark(test, outcome)

    def execute(self, args: list[str]) -> int:
        """Wrap Behave's scenario hooks in this process without changing environment.py.

        Returns:
            The Behave exit code.

        Raises:
            ValueError: If the runner is not a serial Behave run.
        """
        config = import_module("behave.configuration").Configuration(args)

        # Behave 1.2.6 has only the serial runner and no settings for it.
        jobs, runner = getattr(config, "jobs", 1), getattr(config, "runner", RUNNER)
        if jobs != 1 or config.dry_run or runner != RUNNER:
            raise ValueError("Use the default Behave runner with one job and no dry run.")
        scenario = import_module("behave.model").Scenario
        original = scenario.run
        active: Any = None

        # A feature hook can rebuild all example rows. Attach when each attempt actually runs.
        def around(case: Any, runner: Any) -> bool:
            nonlocal active
            active = runner
            return self.attempt(case, runner, original)

        scenario.run = around
        try:
            code = import_module("behave.__main__").run_behave(config)
            if active and active.aborted:
                raise ValueError("Behave aborted. Record the full suite again.")
            if active and code and config.stop and self.selected is None:
                for feature in active.features:
                    if any(c.status.name == "untested" and c.should_run(config) for c in feature.walk_scenarios()):
                        raise ValueError("Behave stopped early. Record the full suite again.")
            return code
        finally:
            scenario.run = original


if __name__ == "__main__":
    BehaveCases.main()
