"""Record Phoenix ConnTest calls or rerun an exact list of ExUnit tests."""

import argparse
import json
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file, write_private
from lesstests.repair.runner import JUnitReport, RunStoppedError, refuse
from lesstests.suite.layout import Call, SuiteRecording

HOOK = Path(__file__).resolve().parents[1] / "support" / "phoenix.exs"
NO_REQUESTS = (
    "No Phoenix requests recorded. Choose test files that send requests with ConnTest verbs such as get and post."
)
NO_OWNER = (
    "A request came from a test without the LessTests line or from another process: {}. "
    "Add the line to the case template of this test, or leave its file out."
)


class PhoenixTests:
    """Run a Phoenix test suite with process ownership and ExUnit outcomes."""

    @staticmethod
    def read(path: Path, code: int, *, strict: bool = False) -> SuiteRecording:
        """Check test ownership, completed requests and the Mix exit code.

        A test without the hook may run next to the others as long as it sends no request.

        Args:
            path: The event file of the hook.
            code: The exit code of Mix.
            strict: Whether every test must have the hook.

        Returns:
            The tests and their recorded calls.

        Raises:
            ValueError: If the events disagree.
            RunStoppedError: If the suite has no end.
        """
        events = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
        owners: list[str] = []
        others: set[str] = set()
        outcomes: dict[str, str] = {}
        calls: list[Call] = []
        pending = False
        if not events or events.pop() != "done":
            raise RunStoppedError("Missing ExUnit suite result.")
        for number, event in enumerate(events):
            if event == "unknown":
                # The hook refuses such a request, so the test that sent it is the next one to fail.
                failed = [e[1] for e in events[number:] if isinstance(e, list) and e[0] == "failed"]
                raise ValueError(NO_OWNER.format(failed[0] if failed else "no test failed on it"))

            # ExUnit reports a result on its own time, so the next test may already be inside a request.
            late = isinstance(event, list) and event[0] != "owner" and event[1:] != owners[-1:]
            if pending and isinstance(event, dict) and owners and event.get("test") == owners[-1]:
                calls.append(Call.from_dict(event))
                pending = False
            elif pending and not late:
                raise ValueError("Incomplete Phoenix request or uncertain owner.")
            elif event == "request":
                pending = True
            elif isinstance(event, list) and len(event) == 2:
                action, test = event
                if action == "owner":
                    owners.append(test)
                elif action == "other":
                    others.add(test)
                elif test not in outcomes and action in ("passed", "failed", "skipped"):
                    outcomes[test] = action
                else:
                    raise ValueError("Unexpected ExUnit result.")
            else:
                raise ValueError("Unexpected Phoenix event.")
        expected_code = 2 if "failed" in outcomes.values() else 0

        # The hook refused these tests, because they share a line with a test of the list.
        outcomes = {test: end for test, end in outcomes.items() if test not in others}
        hooked = set(owners)
        completed = [test for test, end in outcomes.items() if end != "skipped" and (strict or test in hooked)]
        if not outcomes or pending or owners != completed or code != expected_code:
            raise ValueError("Check the ConnCase hook, test order and Mix exit code. Discard this run.")
        return SuiteRecording(list(outcomes), outcomes, calls)

    @classmethod
    def run(cls, paths: list[str], expected: Sequence[str] = ()) -> SuiteRecording:
        """Run Mix with the hook loaded before test compilation.

        Args:
            paths: Test files or folders, each with an optional line.
            expected: The only tests that may run, or nothing to allow all.

        Returns:
            The validated recording.
        """
        with TemporaryDirectory() as folder:
            events = Path(folder) / "events"
            private_file(events, exclusive=True).close()
            env = dict(os.environ, MIX_ENV="test", LESSTESTS_EVENTS=str(events))
            if expected:
                names = Path(folder) / "expected"
                write_private(names, "\n".join(expected))
                env["LESSTESTS_EXPECT"] = str(names)
            command = ["elixir", "-r", str(HOOK), "-S", "mix", "test", "--max-cases", "1", "--seed", "0"]
            command.extend(["--formatter", "LessTests.Formatter", "--formatter", "ExUnit.CLIFormatter"])
            if len(expected) > 1:
                command.extend(["--max-requires", "1"])
            result = subprocess.run(command + paths, env=env, check=False)
            return cls.read(events, result.returncode, strict=bool(expected))

    @staticmethod
    def version() -> tuple[int, int]:
        """Ask Elixir for its version.

        Returns:
            The first two numbers, or zeros if the answer holds none.
        """
        answer = subprocess.run(["elixir", "--short-version"], capture_output=True, text=True, check=False).stdout
        found = re.search(r"^(\d+)\.(\d+)\.", answer, re.MULTILINE)
        return (int(found[1]), int(found[2])) if found else (0, 0)

    @classmethod
    def in_one_start(cls, ids: list[str]) -> dict[str, str]:
        """Run the whole list with one Mix start.

        Returns:
            The outcome of every test, or nothing if Mix cannot run this list in order.
        """
        version = cls.version()

        # Older versions have no --max-requires and load the files in any order.
        if len(ids) < 2 or version < (1, 18):
            return {}

        # From 1.19 on, Mix loads files that are named one by one from last to first.
        lines = [test.partition("#")[0] for test in ids]
        run = cls.run(lines[::-1] if version >= (1, 19) else lines, ids)
        if run.tests == ids:
            return run.outcomes
        print("Mix changed the order of this list. Each test now gets its own Mix start.")
        return {}

    @classmethod
    def replay(cls, ids: list[str], report: Path) -> bool:
        """Run the listed tests in order and check the full names.

        One Mix start runs the whole list. If Mix cannot keep the order, every test gets its own start.

        Returns:
            Whether the run had no test failures.

        Raises:
            ValueError: If the list is ambiguous or Mix ran a different test.
        """
        if (
            not ids
            or len(ids) != len(set(ids))
            or any(not re.fullmatch(r"(?!-)[^#:\n]+\.exs:[1-9]\d*#.+", t) for t in ids)
        ):
            raise ValueError("Expected unique Phoenix test ids.")
        outcomes = cls.in_one_start(ids)
        if not outcomes:
            for test in ids:
                run = cls.run([test.partition("#")[0]], [test])
                if run.tests != [test]:
                    raise ValueError("Mix did not run the exact Phoenix test.")
                outcomes[test] = run.outcomes[test]
        JUnitReport(report).write(outcomes.items())
        return "failed" not in outcomes.values()


def main() -> None:
    """Write suite.jsonl or a JUnit report for repair.

    Raises:
        SystemExit: If a test fails or the recording cannot be trusted.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--file", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("paths", nargs="*")
    args = parser.parse_args()
    if (args.file is None) != (args.report is None) or (args.file and args.paths):
        parser.error("Use --out with test paths or --file with --report.")
    try:
        if args.file:
            ok = PhoenixTests.replay(args.file.read_text("utf-8").splitlines(), args.report)
        else:
            run = PhoenixTests.run(args.paths)
            if not run.calls:
                parser.error(NO_REQUESTS)
            run.save(args.out / "suite.jsonl")
            ok = "failed" not in run.outcomes.values()
        if not ok:
            raise SystemExit(1)
    except (OSError, ValueError) as error:
        refuse(parser, error, args.file is not None)


if __name__ == "__main__":
    main()
