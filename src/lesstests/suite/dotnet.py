"""Install the xUnit hook, record WebApplicationFactory calls or run a repair list."""

import argparse
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file


class Dotnet:
    """Check the method windows against the actual VSTest results, including every theory row."""

    def __init__(self, events: Path, trx: Path, code: int) -> None:
        """Read one serial test assembly.

        Raises:
            ValueError: If the marks and completed tests disagree or calls have ambiguous owners.
        """
        self.windows: list[tuple[str, int, int]] = []
        self.calls: list[str] = []
        self.failed: set[str] = set()
        active = None
        start = last = 0
        with events.open(encoding="utf-8") as file:
            for line in file:
                row = json.loads(line)
                if "error" in row:
                    raise ValueError(row["error"])
                if row["ns"] <= last:
                    raise ValueError("Expected one serial xUnit assembly.")
                last = row["ns"]
                if "start" in row and active is None:
                    active, start = row["start"], last
                elif "end" in row and active == row["end"]:
                    self.windows.append((row["end"], start, last))
                    active = None
                elif active and "method" in row:
                    self.calls.append(line)
                else:
                    raise ValueError("Overlapping tests or HTTP outside a test. Run serially and await all calls.")
        if active or not self.windows:
            raise ValueError("Incomplete xUnit run. Check the hook and test log.")
        self._check(trx, code)

    def _check(self, trx: Path, code: int) -> None:
        """Require one completed result per method invocation.

        Raises:
            ValueError: If VSTest and the hook disagree.
        """
        root = ET.parse(trx).getroot()
        names: dict[str, str] = {}
        for case in root.findall("./{*}TestDefinitions/{*}UnitTest"):
            method = case.find("{*}TestMethod")
            if method is not None:
                names[case.attrib["id"]] = method.attrib["className"] + "#" + method.attrib["name"]
        completed: Counter[str] = Counter()
        for result in root.findall("./{*}Results/{*}UnitTestResult"):
            outcome = result.attrib["outcome"]
            if outcome == "NotExecuted":
                continue
            if outcome not in ("Passed", "Failed"):
                raise ValueError(f"Unexpected VSTest outcome {outcome}.")
            name = names[result.attrib["testId"]]
            completed[name] += 1
            if outcome == "Failed":
                self.failed.add(name)
        if completed != Counter(name for name, _, _ in self.windows) or code != int(bool(self.failed)):
            raise ValueError("The xUnit marks, TRX results and dotnet exit code disagree. Check the test log.")

    def save(self, folder: Path) -> None:
        """Write the two inputs for join into a new folder."""
        folder.mkdir(parents=True)
        with private_file(folder / "exchanges.jsonl") as file:
            file.writelines(self.calls)
        with private_file(folder / "marks.jsonl") as file:
            for test, start, end in self.windows:
                outcome = "failed" if test in self.failed else "passed"
                file.write(json.dumps(dict(test=test, start_ns=start, end_ns=end, outcome=outcome)) + "\n")

    def report(self, ids: list[str], path: Path) -> None:
        """Write one XML case per requested method.

        Raises:
            ValueError: If the runner entered a different set of methods.
        """
        if {test for test, _, _ in self.windows} != set(ids):
            raise ValueError("xUnit entered a different selection. Check the method names and test filter.")
        suite = ET.Element("testsuite")
        for test in ids:
            owner, name = test.split("#")
            case = ET.SubElement(suite, "testcase", classname=owner, name=name)
            if test in self.failed:
                ET.SubElement(case, "failure")
        with private_file(path) as file:
            ET.ElementTree(suite).write(file, encoding="unicode")


def main() -> None:
    """Run in the folder of one xUnit project."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--record", type=Path)
    mode.add_argument("--file", type=Path)
    parser.add_argument("--filter", help="VSTest filter for the initial recording")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        if args.install:
            source = Path(__file__).with_name("plugin") / "LessTests.cs"
            with Path("LessTests.cs").open("xb") as target:
                target.write(source.read_bytes())
            return
        if args.record and args.record.exists():
            parser.error("Use a new folder for the xUnit recording.")
        with TemporaryDirectory() as folder:
            events = Path(folder) / "events"
            env = dict(os.environ, LESSTESTS_DOTNET=str(events), LESSTESTS_DOTNET_REPAIR="0")
            command = ["dotnet", "test", "--no-restore", "--results-directory", folder]
            command.extend(["--logger", "trx;LogFileName=r.trx"])
            ids: list[str] = []
            if args.file:
                if not args.report or args.filter:
                    parser.error("Use --file with --report and no --filter.")
                ids = args.file.read_text(encoding="utf-8").splitlines()
                if not ids or any(not re.fullmatch(r"[\w.]+#\w+", name) for name in ids) or len(set(ids)) != len(ids):
                    parser.error("Expected unique Namespace.Class#Method ids.")
                env["LESSTESTS_DOTNET_REPAIR"] = "1"
                args.filter = "|".join("FullyQualifiedName=" + name.replace("#", ".") for name in ids)
            if args.filter:
                command.extend(["--filter", args.filter])
            code = subprocess.run(command, env=env, check=False).returncode
            if not events.exists():
                parser.error("No xUnit marks. Check LessTests.cs and the test log.")
            run = Dotnet(events, Path(folder) / "r.trx", code)
            if args.file:
                run.report(ids, args.report)
            else:
                run.save(args.record)
    except (OSError, ValueError, KeyError, ET.ParseError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
