"""Record Phoenix ConnTest calls or rerun an exact list of ExUnit tests."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file
from lesstests.repair.runner import JUnitReport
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
            ValueError: If the events disagree or recording stopped early.
        """
        events = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
        owners: list[str] = []
        outcomes: dict[str, str] = {}
        calls: list[Call] = []
        pending = False
        if not events or events.pop() != "done":
            raise ValueError("Missing ExUnit suite result.")
        for number, event in enumerate(events):
            if event == "unknown":
                # The hook refuses such a request, so the test that sent it is the next one to fail.
                failed = [e[1] for e in events[number:] if isinstance(e, list) and e[0] == "failed"]
                raise ValueError(NO_OWNER.format(failed[0] if failed else "no test failed on it"))
            if pending and isinstance(event, dict) and owners and event.get("test") == owners[-1]:
                calls.append(Call.from_dict(event))
                pending = False
            elif pending:
                raise ValueError("Incomplete Phoenix request or uncertain owner.")
            elif event == "request":
                pending = True
            elif isinstance(event, list) and len(event) == 2:
                action, test = event
                if action == "owner":
                    owners.append(test)
                elif test not in outcomes and action in ("passed", "failed", "skipped"):
                    outcomes[test] = action
                else:
                    raise ValueError("Unexpected ExUnit result.")
            else:
                raise ValueError("Unexpected Phoenix event.")
        hooked = set(owners)
        completed = [test for test, end in outcomes.items() if end != "skipped" and (strict or test in hooked)]
        if not outcomes or pending or owners != completed or code != (2 if "failed" in outcomes.values() else 0):
            raise ValueError("Check the ConnCase hook, test order and Mix exit code. Discard this run.")
        return SuiteRecording(list(outcomes), outcomes, calls)

    @classmethod
    def run(cls, paths: list[str], expected: str = "") -> SuiteRecording:
        """Run Mix with the hook loaded before test compilation.

        Returns:
            The validated recording.
        """
        with TemporaryDirectory() as folder:
            events = Path(folder) / "events"
            private_file(events, exclusive=True).close()
            env = dict(os.environ, MIX_ENV="test", LESSTESTS_EVENTS=str(events))
            if expected:
                env["LESSTESTS_EXPECT"] = expected
            command = ["elixir", "-r", str(HOOK), "-S", "mix", "test", "--max-cases", "1", "--seed", "0"]
            command.extend(["--formatter", "LessTests.Formatter", "--formatter", "ExUnit.CLIFormatter"])
            result = subprocess.run(command + paths, env=env, check=False)
            return cls.read(events, result.returncode, strict=bool(expected))

    @classmethod
    def replay(cls, ids: list[str], report: Path) -> bool:
        """Run one file and line per process, in order, and check the full names.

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
        outcomes = {}
        for test in ids:
            run = cls.run([test.partition("#")[0]], test)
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
        parser.error(str(error))


if __name__ == "__main__":
    main()
