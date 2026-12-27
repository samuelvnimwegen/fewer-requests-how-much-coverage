"""Install the test hook, record WebApplicationFactory calls or run a repair list."""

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
from lesstests.repair.runner import JUnitReport, RunStoppedError, refuse
from lesstests.suite.plugin.lesstests_marks import valid_id


class Dotnet:
    """Check the method windows against the actual VSTest results, including every theory row."""

    def __init__(self, events: Path, trx: Path, code: int, runner: str = "xunit") -> None:
        """Read one serial test assembly.

        Raises:
            ValueError: If the marks and completed tests disagree or calls have ambiguous owners.
            RunStoppedError: If a test has no end.
        """
        self.windows: list[tuple[str, int, int]] = []
        self.calls: list[str] = []
        self.failed: set[str] = set()
        self.skipped: set[str] = set()
        self.runner = runner
        active = None
        start = last = 0
        with events.open(encoding="utf-8") as file:
            for line in file:
                row = json.loads(line)
                # A call that got no answer names its method. Every other error makes the owners uncertain.
                if "error" in row and "method" not in row:
                    raise ValueError(row["error"])
                if row["ns"] <= last:
                    raise ValueError("Expected one serial test assembly.")
                last = row["ns"]
                if "start" in row and active is None:
                    active, start = row["start"], last
                    if not valid_id(active):
                        raise ValueError("Each VSTest id must fit on one line.")
                elif "end" in row and active == row["end"]:
                    self.windows.append((row["end"], start, last))
                    active = None
                elif active and "method" in row:
                    self.calls.append(line)
                else:
                    raise ValueError("Overlapping tests or HTTP outside a test. Run serially and await all calls.")
        if active or not self.windows:
            raise RunStoppedError("Incomplete test run. Check the hook and test log.")
        self._check(trx, code)

    @staticmethod
    def needs_vstest() -> None:
        """Look at the global.json that dotnet uses in this folder.

        Raises:
            ValueError: If it selects the newer Microsoft.Testing.Platform.
        """
        folder = Path.cwd()
        file = next((path for path in (up / "global.json" for up in (folder, *folder.parents)) if path.is_file()), None)
        # The SDK allows comments here, which the JSON module refuses.
        text = re.sub(r"(?m)^\s*//.*|/\*.*?\*/", "", file.read_text(encoding="utf-8-sig")) if file else ""
        if re.search(r'"runner"\s*:\s*"Microsoft\.Testing\.Platform"', text, re.IGNORECASE):
            raise ValueError(
                f"{file} selects Microsoft.Testing.Platform. This wrapper needs VSTest. "
                "The .NET guide says how to switch in a copy of the project."
            )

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
        marked = Counter(name for name, _, _ in self.windows)
        for result in root.findall("./{*}Results/{*}UnitTestResult"):
            outcome = result.attrib["outcome"]
            if outcome == "NotExecuted" and self.runner == "xunit":
                continue
            name = names[result.attrib["testId"]]
            if self.runner == "mstest":
                name += ":" + result.attrib["testName"]
            if outcome == "NotExecuted":
                if name not in marked:
                    continue
                self.skipped.add(name)
            elif outcome not in ("Passed", "Failed"):
                raise ValueError(f"Unexpected VSTest outcome {outcome}.")
            completed[name] += 1
            if outcome == "Failed":
                self.failed.add(name)
        if again := [name for name in marked if 0 < completed[name] < marked[name]]:
            raise ValueError(f"{again[0]} ran more than once. Turn retries off and run again.")
        if completed != marked or code != int(bool(self.failed)):
            raise ValueError("The test marks, TRX results and dotnet exit code disagree. Check the test log.")
        if self.runner != "xunit":
            self.selection([name for name, _, _ in self.windows], self.runner)

    @staticmethod
    def selection(ids: list[str], runner: str) -> str:
        """Build a literal VSTest filter for the requested cases.

        Returns:
            One expression including the display name for MSTest rows.

        Raises:
            ValueError: If identifiers are empty, malformed or repeated.
        """
        filters = []
        for test in ids:
            owner, _, name = test.partition("#")
            if not re.fullmatch(r"[\w.]+", owner) or not name or not valid_id(test) or test.strip() != test:
                raise ValueError("Expected Class#Name on one line.")
            if runner == "nunit":
                literal = re.sub(r"([\\'])", r"\\\1", name)
                filters.append(f"test == '{owner}.{literal}'")
            elif runner == "mstest":
                method, _, display = re.sub(r"([\\()&|=!~])", r"\\\1", name).partition(":")
                if not re.fullmatch(r"\w+", method) or not display:
                    raise ValueError("Expected Class#Method:DisplayName for MSTest.")
                filters.append(f"(FullyQualifiedName={owner}.{method}&Name={display})")
            else:
                if not re.fullmatch(r"\w+", name):
                    raise ValueError("Expected Class#Method for xUnit.")
                filters.append(f"FullyQualifiedName={owner}.{name}")
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("Expected a nonempty list of unique test ids.")
        return (" or " if runner == "nunit" else "|").join(filters)

    def _outcome(self, test: str) -> str:
        return "failed" if test in self.failed else "skipped" if test in self.skipped else "passed"

    def save(self, folder: Path) -> None:
        """Write the two inputs for join into a new folder."""
        folder.mkdir(parents=True)
        with private_file(folder / "exchanges.jsonl") as file:
            file.writelines(self.calls)
        with private_file(folder / "marks.jsonl") as file:
            for test, start, end in self.windows:
                outcome = self._outcome(test)
                file.write(json.dumps(dict(test=test, start_ns=start, end_ns=end, outcome=outcome)) + "\n")

    def report(self, ids: list[str], path: Path) -> None:
        """Write one XML case per requested method.

        Raises:
            ValueError: If the runner entered a different set of methods.
        """
        actual = [test for test, _, _ in self.windows]
        if set(actual) != set(ids) or (self.runner != "xunit" and actual != ids):
            raise ValueError("VSTest entered a different selection or order. Check the names and filter.")
        JUnitReport(path).write((test, self._outcome(test)) for test in ids)


def main() -> None:
    """Run in the folder of one test project.

    Raises:
        SystemExit: If the suite failed or its results cannot be verified.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runner", choices=("xunit", "mstest", "nunit"), default="xunit")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", action="store_true")
    mode.add_argument("--record", type=Path)
    mode.add_argument("--file", type=Path)
    parser.add_argument("--filter", help="VSTest filter for the initial recording")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    try:
        Dotnet.needs_vstest()
        if args.install:
            source = Path(__file__).with_name("plugin") / "LessTests.cs"
            with Path("LessTests.cs").open("xb") as target:
                if args.runner != "xunit":
                    target.write(f"#define {args.runner.upper()}\n".encode())
                target.write(source.read_bytes())
            return
        if args.record and args.record.exists():
            parser.error("Use a new folder for the recording.")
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
                env["LESSTESTS_DOTNET_REPAIR"] = "1"
                args.filter = Dotnet.selection(ids, args.runner)
            if args.file and args.runner != "xunit":
                # Avoid MSBuild splitting multiple arguments inside quoted row names.
                settings = Path(folder) / "pick.runsettings"
                root = ET.Element("RunSettings")
                group, field = ("NUnit", "Where") if args.runner == "nunit" else ("RunConfiguration", "TestCaseFilter")
                ET.SubElement(ET.SubElement(root, group), field).text = args.filter
                ET.ElementTree(root).write(settings, encoding="utf-8")
                command.extend(["--settings", str(settings)])
            elif args.filter:
                command.extend(["--filter", args.filter])
            code = subprocess.run(command, env=env, check=False).returncode
            trx = Path(folder) / "r.trx"
            if not events.exists() or not trx.exists():
                what = "VSTest results" if events.exists() else "test marks"
                parser.error(
                    f"No {what}. Check LessTests.cs and the test log. "
                    "If the log names Microsoft.Testing.Platform, see that part of the .NET guide."
                )
            run = Dotnet(events, trx, code, args.runner)
            if args.file:
                run.report(ids, args.report)
            else:
                run.save(args.record)
            if code:
                raise SystemExit(code)
    except (OSError, ValueError, KeyError, ET.ParseError) as error:
        refuse(parser, error, args.file is not None)


if __name__ == "__main__":
    main()
