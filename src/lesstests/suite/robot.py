"""Run Robot Framework with exact test selection and a listener around setup and teardown."""

import os
from importlib import import_module
from typing import Any
from urllib.parse import quote

from lesstests.suite.serial_cases import SerialCases


class RobotCases(SerialCases):
    """Run Robot Framework serially, with one id per source file and test name."""

    ROBOT_LISTENER_API_VERSION = 3

    @staticmethod
    def identity(test: Any) -> str:
        """Name the source and case without treating pattern characters as filters.

        Returns:
            A single line id for the control port and JUnit.
        """
        path = quote(os.path.relpath(test.source), safe="/ ")
        return f"robot/{path}#{quote(test.name, safe=' *?[]')}"

    def visit_suite(self, suite: Any) -> None:
        """Filter the built suite before setup. Robot can log modifier errors and continue."""
        names = [self.identity(test) for test in self._tests(suite)]
        if len(set(names)) != len(names):
            self.error = "Duplicate Robot test names in one source. Use unique names."
        if self.selected is not None and [name for name in names if name in self.wanted] != self.selected:
            self.error = "Cannot find the exact Robot test list in order."
        if self.error or self.selected is not None:
            self._filter(suite)
            suite.remove_empty_suites()

    def _tests(self, suite: Any) -> list[Any]:
        """Walk the nested suites. Robot has its own all_tests only since 6.1.

        Returns:
            The tests in run order.
        """
        return [*suite.tests, *(test for child in suite.suites for test in self._tests(child))]

    def _filter(self, suite: Any) -> None:
        suite.tests = [test for test in suite.tests if not self.error and self.identity(test) in self.wanted]
        for child in suite.suites:
            self._filter(child)

    def start_test(self, data: Any, result: Any) -> None:
        """Open the test window before setup."""
        self.mark(self.identity(data), "start")

    def end_test(self, data: Any, result: Any) -> None:
        """Include teardown and map skips separately from failures."""
        outcome = {"PASS": "passed", "FAIL": "failed"}.get(result.status, "skipped")
        self.mark(self.identity(data), outcome)
        interrupted = outcome == "failed" and getattr(result, "message", "") == "Execution terminated by signal"
        if interrupted or "robot:exit" in getattr(result, "tags", ()):
            self.error = "Robot stopped early. Record the full suite again."

    def execute(self, args: list[str]) -> int:
        """Use the project's Robot installation and keep its configured listeners.

        Returns:
            The Robot exit code.

        Raises:
            ValueError: For invalid arguments or an unusable run.
        """
        runner = import_module("robot.run").RobotFramework()
        try:
            options, paths = runner.parse_arguments(args)
        except import_module("robot.errors").DataError as error:
            raise ValueError(str(error)) from error
        options.setdefault("prerunmodifier", []).append(self)
        options.setdefault("listener", []).append(self)
        code = runner.execute(*paths, **options)
        if code > 250:
            raise ValueError(self.error or "Robot could not run the suite. Check its output.")
        return code


if __name__ == "__main__":
    RobotCases.main()
