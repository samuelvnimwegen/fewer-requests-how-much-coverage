"""Record Rails integration tests or Rack::Test calls, or check an ordered repair list."""

import argparse
import os
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file, write_private
from lesstests.repair.runner import JUnitReport, RunStoppedError, refuse
from lesstests.suite.watch import EXCHANGES, MARKS, SuiteJoin


class RailsTests:
    """Run the project's Minitest or RSpec suite in one Ruby process."""

    def __init__(self, framework: str, files: list[str], *, rack: bool = False) -> None:
        """Keep the original file order for discovery. With rack also record direct Rack::Test calls."""
        self.framework = framework
        self.files = files
        self.rack = rack

    def _invoke(self, folder: Path) -> int:
        script = Path(__file__).with_name("plugin") / "lesstests.rb"
        command = ["bundle", "exec", "ruby", "-Itest", "-Ispec", str(script), self.framework, *self.files]
        env = dict(os.environ, RAILS_ENV="test", PARALLEL_WORKERS="1", LESSTESTS_RUBY_RUN=str(folder))
        env.pop("LESSTESTS_RUBY_RACK", None)
        if self.rack:
            env |= {"RACK_ENV": "test", "LESSTESTS_RUBY_RACK": "1"}
        return subprocess.run(command, env=env, check=False).returncode

    def _tests(self, ids: list[str]) -> None:
        if not ids or len(ids) != len(set(ids)):
            raise ValueError("Expected a nonempty list of unique Rails test ids.")
        for test in ids:
            owner, _, name = test.partition("#")
            if not owner or not name or test.strip() != test or test.splitlines() != [test]:
                raise ValueError("Expected one Rails test id per line.")
            if (owner == "rspec") != (self.framework == "rspec"):
                raise ValueError("Check the Rails framework and test ids.")
            if owner == "rspec" and not re.fullmatch(r"[^-].*\.rb\[\d+(?::\d+)*\]( .+)?", name):
                raise ValueError("Expected an RSpec file with one example id.")

    def _results(self, folder: Path) -> tuple[SuiteJoin, int]:
        code = self._invoke(folder)
        if (folder / "invalid").exists():
            raise ValueError("Unsupported Rails run. Check for parallel tests, background requests or streaming input.")
        if not (folder / MARKS).exists():
            raise RunStoppedError("No Rails tests completed. Check the test files and log.")
        if not (folder / "complete").exists():
            raise RunStoppedError("Rails stopped before the end of the run.")
        join = SuiteJoin.read(folder / MARKS)
        if self.framework == "rspec" and (folder / "complete").read_text() != str(len(join.marks)):
            raise ValueError("RSpec stopped early. Record the full suite again without fail_fast.")
        ids = [mark.test for mark in join.marks]
        if twice := [test for test, runs in Counter(ids).items() if runs > 1]:
            raise ValueError(f"{twice[0]} ran twice. Turn retries off and record again.")
        self._tests(ids)
        end = -1
        for mark in join.marks:
            if mark.start_ns < end or mark.end_ns < mark.start_ns:
                raise ValueError("Overlapping Rails tests. Use serial execution.")
            if mark.outcome not in {"passed", "failed", "skipped"}:
                raise ValueError("Unknown Rails test outcome.")
            end = mark.end_ns
        if code not in (0, 1) or bool(code) != any(mark.outcome == "failed" for mark in join.marks):
            raise ValueError("Rails exit status and results disagree. Check the test log.")
        return join, code

    def record(self, output: Path) -> int:
        """Join integration requests with the running test.

        Returns:
            The framework exit code.

        Raises:
            ValueError: If the suite made no integration requests.
        """
        output.mkdir(parents=True, exist_ok=False)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            join, code = self._results(folder)
            if not (folder / EXCHANGES).exists():
                hint = "Check the test files." if self.rack else "Add --rack if the tests use Rack::Test."
                raise ValueError(f"No Rails integration requests recorded. {hint}")
            for name in (MARKS, EXCHANGES):
                with (folder / name).open("rb") as source, private_file(output / name) as target:
                    shutil.copyfileobj(source, target.buffer)
        _, count = join.write(output)
        print(f"Recorded {count} requests in {len(join.marks)} {'Ruby' if self.rack else 'Rails'} tests.")
        if join.unanswered:
            print(f"{join.unanswered} with no answer. See {EXCHANGES}.")
        return code

    def run(self, ids: list[str], report: Path) -> int:
        """Verify the exact test list before publishing a JUnit report.

        Returns:
            The framework exit code.

        Raises:
            ValueError: If the executed ids or their order changed.
        """
        self._tests(ids)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            write_private(folder / "pick", "".join(f"{test}\n" for test in ids))
            join, code = self._results(folder)
        if [mark.test for mark in join.marks] != ids:
            raise ValueError(
                "Rails ran a different list or order. Check files and test discovery. "
                "Record again if the tests changed."
            )
        JUnitReport(report).write(((mark.test, mark.outcome) for mark in join.marks), join.again)
        return code


def main() -> int:
    """Record or check a Rails suite.

    Returns:
        The framework exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="record into a new folder")
    mode.add_argument("--file", type=Path, help="run these Rails ids in order")
    parser.add_argument("--report", type=Path, help="write the verified JUnit XML")
    parser.add_argument("--rspec", action="store_true", help="use request specs instead of Minitest")
    parser.add_argument("--rack", action="store_true", help="also record Rack::Test calls, as in Sinatra or Grape")
    parser.add_argument("files", nargs="+", help="Rails integration test files")
    args = parser.parse_args()
    runner = RailsTests("rspec" if args.rspec else "minitest", args.files, rack=args.rack)
    try:
        if args.out:
            if args.report:
                parser.error("--report needs --file")
            return runner.record(args.out)
        if not args.report:
            parser.error("--file needs --report")
        return runner.run(args.file.read_text(encoding="utf-8").splitlines(), args.report)
    except (OSError, ValueError) as error:
        refuse(parser, error, args.file is not None)


if __name__ == "__main__":
    raise SystemExit(main())
