"""Record serial test windows or verify a repair list in the suite's own environment."""

import argparse
import http.client
import os
from abc import ABC, abstractmethod
from pathlib import Path

from lesstests.repair.runner import JUnitReport, refuse
from lesstests.suite.control import Control


class SerialCases(ABC):
    """Keep only the final outcome and require the exact requested order."""

    def __init__(self, port: int | None, selected: list[str] | None) -> None:
        """Read the selection before the runner starts.

        Raises:
            ValueError: For an empty list or duplicate ids.
        """
        self.port = port
        self.selected = selected
        self.wanted = set(selected or [])
        if selected is not None and (not selected or len(self.wanted) != len(selected)):
            raise ValueError("Use a nonempty list of unique test ids.")
        self.results: dict[str, str] = {}
        self.retried: set[str] = set()
        self.error = ""

    def mark(self, test: str, event: str) -> None:
        """Remember callback errors even when the runner catches listener exceptions."""
        if event == "start" and test in self.results:
            event = "retry"

            # A Robot listener that retries can turn the failed attempt into a skip.
            if self.results[test] != "passed":
                self.retried.add(test)
        if event in ("passed", "failed", "skipped"):
            self.results[test] = event
        if self.port and not self.error:
            try:
                Control.send(self.port, event, test)
            except (OSError, ValueError, http.client.HTTPException) as error:
                self.error = f"Control callback failed. Discard this run. {error}"

    @abstractmethod
    def execute(self, args: list[str]) -> int:
        """Run the suite with the runner's own arguments.

        Returns:
            Its exit code.
        """

    def finish(self, code: int, report: Path | None) -> None:
        """Publish the report only after all requested cases ran in order.

        Raises:
            ValueError: If callbacks, selection or runner status disagree.
        """
        if self.error:
            raise ValueError(self.error)
        if not self.results or (self.selected is not None and list(self.results) != self.selected):
            raise ValueError(
                "The runner did not finish the exact test list in order. Discard this run. "
                "Record again if the tests changed."
            )
        if bool(code) != ("failed" in self.results.values()):
            raise ValueError("The runner status disagrees with the test outcomes. Check suite hooks and runner errors.")
        if report:
            JUnitReport(report).write(self.results.items(), self.retried)

    @classmethod
    def main(cls) -> None:
        """Parse adapter options followed by -- and the suite command arguments.

        Raises:
            SystemExit: If tests failed or the recording cannot be trusted.
        """
        parser = argparse.ArgumentParser(description=cls.__doc__, allow_abbrev=False)
        parser.add_argument("--control", type=int, help="loopback control port printed by watch")
        parser.add_argument("--file", type=Path, help="ordered ids to run")
        parser.add_argument("--report", type=Path, help="JUnit XML file for repair")
        parser.add_argument("runner", nargs=argparse.REMAINDER)
        args = parser.parse_args()
        if not args.control and not (args.file and args.report):
            parser.error("Use --control for recording or --file and --report for repair.")
        if args.control is not None and not 1 <= args.control <= 65535:
            parser.error("Give the printed control port from 1 to 65535.")
        if args.runner[:1] != ["--"] or len(args.runner) < 2:
            parser.error("Give the runner arguments after --.")
        if any(name.startswith(("PABOT", "BEHAVEX")) for name in os.environ) or any(
            opt.split("=")[0] in ("--processes", "--parallel", "--jobs", "-j") for opt in args.runner
        ):
            parser.error("Run serially without Pabot or BehaveX.")
        try:
            cases = cls(args.control, args.file.read_text("utf-8").splitlines() if args.file else None)
            if args.control:
                Control.send(args.control, "begin", "")
            code = cases.execute(args.runner[1:])
            cases.finish(code, args.report)
            if args.control:
                Control.send(args.control, "done", "")
            raise SystemExit(int(bool(code)))
        except (OSError, ValueError, ImportError, http.client.HTTPException) as error:
            refuse(parser, error, args.file is not None)
