"""Record or check one Cargo integration test target with the standard Rust test harness."""

import argparse
import http.client
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from lesstests.privacy import private_file


@dataclass(frozen=True)
class RustTests:
    """One compiled test binary, run once per exact test name."""

    target: str
    binary: Path

    @classmethod
    def build(cls, target: str) -> "RustTests":
        """Build a single integration test target with Cargo.

        Returns:
            The executable reported by Cargo.

        Raises:
            ValueError: If Cargo did not produce exactly one matching test binary.
        """
        command = ["cargo", "test", "--test", target, "--no-run", "--message-format=json-render-diagnostics"]
        result = subprocess.run(command, stdout=subprocess.PIPE, check=False)
        if result.returncode:
            raise ValueError(f"Cargo could not build test target {target!r}.")
        binaries = [
            Path(row["executable"])
            for row in map(json.loads, result.stdout.splitlines())
            if row["reason"] == "compiler-artifact"
            and row["target"]["kind"] == ["test"]
            and row["target"]["name"] == target
            and row.get("executable")
        ]
        if len(binaries) != 1:
            raise ValueError("Run from one package with exactly one matching Cargo integration test target.")
        return cls(target, binaries[0])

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
            ValueError: If the harness did not finish exactly this test.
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
        raise ValueError(f"Rust did not finish exactly {name!r} with a consistent result. Discard this run.")

    @staticmethod
    def mark(port: int, event: str, test: str) -> None:
        """Wait for the local control port to acknowledge a test boundary.

        Raises:
            ValueError: If the control port rejects the mark.
        """
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("POST", f"/{event}", test.encode())
            if connection.getresponse().status != 204:
                raise ValueError(f"Control port rejected {event} for {test!r}. Discard this run.")
        finally:
            connection.close()

    def run(self, port: int | None, selected: list[str] | None, report: Path | None) -> bool:
        """Run each requested test in order and publish only a complete report.

        Returns:
            Whether the run had no test failures.

        Raises:
            ValueError: If the ids or results do not match the test target.
        """
        names = self.discover()
        ids = list(names) if selected is None else selected
        if not ids or len(set(ids)) != len(ids) or set(ids) - names.keys():
            raise ValueError("Expected a nonempty list of unique test ids from this Rust target.")
        suite = ET.Element("testsuite")
        for test in ids:
            name = names[test]
            if port is not None:
                self.mark(port, "start", test)
            command = [self.binary, "--test-threads=1", "--exact", name, "--format", "pretty", "--color", "never"]
            result = subprocess.run(command, stdout=subprocess.PIPE, check=False)
            text = result.stdout.decode(errors="replace")
            print(text, end="")
            outcome = self.outcome(name, text, result.returncode)
            if port is not None:
                self.mark(port, outcome, test)
            case = ET.SubElement(suite, "testcase", classname=f"rust.{self.target}", name=name)
            if outcome != "passed":
                ET.SubElement(case, "skipped" if outcome == "skipped" else "failure")
        if report is not None:
            with private_file(report) as output:
                ET.ElementTree(suite).write(output, encoding="unicode")
        return suite.find("testcase/failure") is None


def main() -> None:
    """Record all tests through the control port or write a JUnit report for repair.

    Raises:
        SystemExit: If a test fails or the run cannot be trusted.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", required=True, help="Cargo integration test target")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--control", type=int, help="local control port from watch")
    mode.add_argument("--file", type=Path, help="ordered list of Rust test ids")
    parser.add_argument("--report", type=Path, help="JUnit XML path for repair")
    args = parser.parse_args()
    if (args.file is None) != (args.report is None):
        parser.error("Use --file and --report together for repair.")
    if args.control is not None and not 1 <= args.control <= 65535:
        parser.error("Use the printed control port from 1 to 65535.")
    try:
        selected = args.file.read_text("utf-8").splitlines() if args.file is not None else None
        if not RustTests.build(args.test).run(args.control, selected, args.report):
            raise SystemExit(1)
    except (OSError, ValueError, http.client.HTTPException) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
