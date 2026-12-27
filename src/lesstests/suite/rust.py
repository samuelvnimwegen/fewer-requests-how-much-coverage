"""Record or check one Cargo test target with the standard Rust test harness."""

import argparse
import http.client
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file
from lesstests.repair.runner import JUnitReport, RunStoppedError, refuse
from lesstests.suite.control import Control

RECORD = "LESSTESTS_RUST_RECORD"


@dataclass(frozen=True)
class RustTests:
    """One compiled test binary, run once per exact test name."""

    target: str
    binary: Path

    @classmethod
    def build(cls, target: str | None, kind: str = "test") -> "RustTests":
        """Build a single test target with Cargo. The kind is `test`, `bin` or `lib`, and a library needs no name.

        Returns:
            The executable reported by Cargo.

        Raises:
            ValueError: If Cargo did not produce exactly one matching test binary.
        """
        chosen = [f"--{kind}", *([target] if target else [])]
        command = ["cargo", "test", *chosen, "--no-run", "--message-format=json-render-diagnostics"]
        result = subprocess.run(command, stdout=subprocess.PIPE, check=False)
        if result.returncode:
            raise ValueError(f"Cargo could not build test target {target or kind!r}.")
        binaries = [
            (row["target"]["name"], Path(row["executable"]))
            for row in map(json.loads, result.stdout.splitlines())
            if row["reason"] == "compiler-artifact"
            and (row["target"]["kind"] == ["test"] if kind == "test" else row["profile"]["test"])
            and (target is None or row["target"]["name"] == target)
            and row.get("executable")
        ]
        if len(binaries) != 1:
            raise ValueError("Run from one package with exactly one matching Cargo test target.")
        return cls(*binaries[0])

    def discover(self) -> dict[str, str]:
        """List the harness names without running their bodies.

        Returns:
            The test names by full repair id, in listing order.

        Raises:
            ValueError: If the list is missing, ambiguous or includes benchmarks.
        """
        result = subprocess.run([self.binary, "--list", "--format", "terse"], stdout=subprocess.PIPE, check=False)
        names: dict[str, str] = {}
        for line in result.stdout.decode().splitlines():
            name, _, kind = line.rpartition(": ")
            test = f"rust.{self.target}#{name}"
            if kind != "test" or not name or name.startswith("-") or test in names:
                raise ValueError(f"Unexpected Rust test listing: {line!r}")
            names[test] = name
        if result.returncode or not names:
            raise ValueError("Could not list Rust tests. Use the standard test harness.")
        return names

    @staticmethod
    def outcome(name: str, text: str, code: int) -> str:
        """Check the selected name, the final counts and the process exit code together.

        Returns:
            The outcome of the single selected test.

        Raises:
            RunStoppedError: If the harness did not finish exactly this test.
        """
        lines = text.strip().splitlines()
        if len(lines) >= 3 and lines[0] == "running 1 test":
            status = re.fullmatch(
                rf"test {re.escape(name)}(?: - should panic)? \.\.\. (ok|FAILED|ignored(?:, .*)?)", lines[1]
            )
            counts = re.fullmatch(
                r"test result: (ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored; "
                r"0 measured; \d+ filtered out; .*",
                lines[-1],
            )
            if status and counts:
                outcome = {
                    ("ok", "ok", "1", "0", "0", 0): "passed",
                    ("FAILED", "FAILED", "0", "1", "0", 101): "failed",
                    ("ignored", "ok", "0", "0", "1", 0): "skipped",
                }.get((status[1].partition(",")[0], counts[1], counts[2], counts[3], counts[4], code))
                if outcome:
                    return outcome
        raise RunStoppedError(f"Rust did not finish exactly {name!r} with a consistent result. Discard this run.")

    mark = staticmethod(Control.send)

    @staticmethod
    def install(target: Path, framework: str = "axum") -> None:
        """Copy the recording layer for `axum` or `actix` into the tests."""
        folder = Path(__file__).with_name("plugin")
        source = [(folder / f"lesstests_{part}.rs").read_text(encoding="utf-8") for part in (framework, "row")]
        with target.open("x", encoding="utf-8") as file:
            file.writelines(source)

    def _one(self, name: str, log: Path | None = None) -> str:
        """Run one test in its own process. The layer appends its requests to the log.

        Returns:
            The checked outcome.
        """
        command = [self.binary, "--test-threads=1", "--exact", name, "--format", "pretty", "--color", "never"]
        env = {key: value for key, value in os.environ.items() if key != RECORD} | ({RECORD: str(log)} if log else {})
        result = subprocess.run(command, stdout=subprocess.PIPE, check=False, env=env)
        text = result.stdout.decode(errors="replace")
        print(text, end="")
        return self.outcome(name, text, result.returncode)

    def record(self, path: Path) -> bool:
        """Run every test and join the requests the layer saw with it.

        Returns:
            Whether the run had no test failures.

        Raises:
            FileExistsError: If the requested recording already exists.
            ValueError: If the layer saw no request.
        """
        from lesstests.suite.layout import Call, SuiteRecording

        if path.exists():
            raise FileExistsError(f"Choose a new recording file. {path} already exists.")
        outcomes: dict[str, str] = {}
        calls: list[Call] = []
        with TemporaryDirectory() as folder:
            for number, (test, name) in enumerate(self.discover().items()):
                log = Path(folder).resolve() / str(number)
                outcomes[test] = self._one(name, log)
                for line in log.read_text(encoding="utf-8").splitlines() if log.exists() else []:
                    method, target, sent, status, answer = line.split("\t")
                    body, reply = bytes.fromhex(sent), bytes.fromhex(answer)
                    calls.append(Call(test, method, target, int(status) or None, body, reply))
        if not calls:
            raise ValueError("No requests recorded. Add the layer of --install to the app your tests call.")
        unanswered = sum(call.status is None for call in calls)
        suite = SuiteRecording(list(outcomes), outcomes, calls, unanswered=unanswered)
        path.parent.mkdir(parents=True, exist_ok=True)
        with private_file(path, exclusive=True) as output:
            suite.write_head(output, len(calls))
            output.writelines(json.dumps(call.to_dict()) + "\n" for call in calls)
        print(f"Recorded {len(calls)} requests in {len(outcomes)} Rust tests in {path}.")
        if unanswered:
            print(f"{unanswered} with no answer.")
        quiet = sum(outcomes[test] == "passed" for test in outcomes.keys() - {call.test for call in calls})
        if quiet:
            print(f"{quiet} passing test{'s' if quiet != 1 else ''} with no recorded request.")
        return "failed" not in outcomes.values()

    def run(self, port: int | None, selected: list[str] | None, report: Path | None) -> bool:
        """Run each requested test in order and publish only a complete report.

        Returns:
            Whether the run had no test failures.

        Raises:
            ValueError: If the ids or results do not match the test target.
        """
        if port is not None:
            self.mark(port, "begin", "")
        names = self.discover()
        ids = list(names) if selected is None else selected
        if not ids or len(set(ids)) != len(ids) or set(ids) - names.keys():
            raise ValueError("Expected a nonempty list of unique test ids from this Rust target.")
        outcomes = {}
        for test in ids:
            name = names[test]
            if port is not None:
                self.mark(port, "start", test)
            outcome = self._one(name)
            if port is not None:
                self.mark(port, outcome, test)
            outcomes[test] = outcome
        if report is not None:
            JUnitReport(report).write(outcomes.items())
        if port is not None:
            self.mark(port, "done", "")
        return "failed" not in outcomes.values()


def main() -> None:
    """Record all tests through the control port or write a JUnit report for repair.

    Raises:
        SystemExit: If a test fails or the run cannot be trusted.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--test", help="Cargo integration test target")
    target.add_argument("--bin", help="unit tests of this binary")
    target.add_argument("--lib", action="store_true", help="unit tests of the library")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--control", type=int, help="local control port from watch")
    mode.add_argument("--file", type=Path, help="ordered list of Rust test ids")
    mode.add_argument("--record", type=Path, help="record calls without a port in a new suite.jsonl")
    mode.add_argument("--install", type=Path, metavar="FILE", help="create the recording layer, as src/lesstests.rs")
    parser.add_argument("--report", type=Path, help="JUnit XML path for repair")
    parser.add_argument("--actix", action="store_true", help="install the layer for Actix Web and not for axum")
    args = parser.parse_args()
    if (args.file is None) != (args.report is None):
        parser.error("Use --file and --report together for repair.")
    if args.actix and args.install is None:
        parser.error("Use --actix with --install.")
    if args.control is not None and not 1 <= args.control <= 65535:
        parser.error("Use the printed control port from 1 to 65535.")
    kind = "test" if args.test else "bin" if args.bin else "lib"
    if (args.install is None) != bool(args.test or args.bin or args.lib):
        parser.error("Name one Cargo target with --test, --bin or --lib. Only --install needs none.")
    try:
        if args.install is not None:
            RustTests.install(args.install, "actix" if args.actix else "axum")
            return
        selected = args.file.read_text("utf-8").splitlines() if args.file is not None else None
        tests = RustTests.build(args.test or args.bin, kind)
        if not (tests.record(args.record) if args.record else tests.run(args.control, selected, args.report)):
            raise SystemExit(1)
    except (OSError, ValueError, http.client.HTTPException) as error:
        refuse(parser, error, args.file is not None)


if __name__ == "__main__":
    main()
