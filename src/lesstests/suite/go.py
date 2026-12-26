"""Install the Go test hook or run a repair list in one Go package."""

import argparse
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from lesstests.privacy import private_file, write_private


class GoTests:
    """One exact list of Go leaf tests with their full subtest paths."""

    def __init__(self, ids: list[str]) -> None:
        """Check the ids before starting Go.

        Raises:
            ValueError: If the list is empty, ambiguous or from another runner.
        """
        self.names = [test.removeprefix("go#") for test in ids]
        if not ids or any(not test.startswith("go#Test") for test in ids) or len(set(ids)) != len(ids):
            raise ValueError("Expected a nonempty list of unique go#Test names.")
        self.parents = {name[: match.start()] for name in self.names for match in re.finditer("/", name)}
        if any("/" not in parent for parent in self.parents.intersection(self.names)):
            raise ValueError("Select Go leaf tests only. A selected path also names a parent.")

    @property
    def pattern(self) -> str:
        """Go splits on unescaped slashes and bars before matching the individual parts."""
        return "|".join("/".join(f"^{re.escape(part)}$" for part in name.split("/")) for name in self.names)

    @staticmethod
    def install(package: str, target: Path) -> None:
        """Copy the standalone hook into a test package.

        Raises:
            ValueError: If the package name is invalid.
        """
        if not package.isidentifier():
            raise ValueError("Give the package name at the top of your Go test file.")
        template = Path(__file__).with_name("plugin") / "lesstests_test.go"
        source = template.read_text(encoding="utf-8").replace("package example", f"package {package}", 1)
        with target.open("x", encoding="utf-8") as file:
            file.write(source)

    def run(self, path: Path) -> None:
        """Run the selected paths and verify which test bodies the hook entered.

        Raises:
            ValueError: If a test body is missing, extra or out of order.
        """
        command = ["go", "test", "-json", "-count=1", "-parallel=1", "-shuffle=off", "-run", self.pattern, "."]
        env = os.environ.copy()
        env.pop("LESSTESTS_CONTROL_PORT", None)
        with TemporaryDirectory() as folder, TemporaryFile(mode="w+", encoding="utf-8") as events:
            pick = Path(folder) / "pick"
            write_private(pick, "\n" + "\n".join(self.names) + "\n")
            env["LESSTESTS_GO_PICK"] = str(pick.resolve())
            result = subprocess.run(command, env=env, stdout=events, check=False)
            events.seek(0)
            seen = pick.with_suffix(".seen")
            if not seen.exists() or seen.read_text(encoding="utf-8").splitlines() != self.names:
                for line in events:
                    print(json.loads(line).get("Output", ""), end="")
                raise ValueError("Go entered a different test list or order. Check the hook and t.Parallel.")
            self.report(events, result.returncode, path)

    def report(self, events: Iterable[str], code: int, path: Path) -> None:
        """Use completed Go results for repair without relying on event timestamps.

        Raises:
            ValueError: If the package or selected tests did not give one consistent result.
        """
        wanted = set(self.names)
        started: set[str] = set()
        results: dict[str, str] = {}
        for line in events:
            event = json.loads(line)
            name, action = event.get("Test", ""), event["Action"]
            if action == "output":
                print(event["Output"], end="")
            if action not in ("run", "pass", "fail", "skip"):
                continue
            if action == "run":
                if name in started:
                    raise ValueError(f"Go ran {name!r} more than once.")
                started.add(name)
            else:
                if name in results:
                    raise ValueError(f"Duplicate Go result for {name!r}.")
                results[name] = action

        for name in results.keys() - wanted - self.parents - {""}:
            if results[name] != "skip":
                raise ValueError(f"Go ran an unexpected test {name!r}. Check subtest paths.")
        completed = [name for name in results if name in wanted]
        if completed != self.names or started != results.keys() - {""}:
            raise ValueError("Go did not finish the exact test list in order. Check t.Parallel and subtest names.")
        failed = {name for name in self.names if results[name] == "fail"}
        if code != int(bool(failed)) or results.get("") != ("fail" if failed else "pass"):
            raise ValueError("Go package result does not match the selected tests. Check TestMain and the test log.")
        for parent in self.parents - wanted:
            if results.get(parent) == "fail" and not any(name.startswith(parent + "/") for name in failed):
                raise ValueError(f"Go parent {parent!r} failed outside the selection.")

        suite = ET.Element("testsuite")
        for name in self.names:
            case = ET.SubElement(suite, "testcase", classname="go", name=name)
            if results[name] != "pass":
                ET.SubElement(case, "skipped" if results[name] == "skip" else "failure")
        with private_file(path) as output:
            ET.ElementTree(suite).write(output, encoding="unicode")


def main() -> None:
    """Install the Go hook or write a JUnit report for repair."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", metavar="PACKAGE", help="create lesstests_test.go in this package")
    mode.add_argument("--file", type=Path, help="ordered list of Go test ids")
    parser.add_argument("--report", type=Path, help="write the JUnit XML report here")
    args = parser.parse_args()
    try:
        if args.install is not None:
            GoTests.install(args.install, Path("lesstests_test.go"))
        elif args.report is None:
            parser.error("--file needs --report")
        else:
            GoTests(args.file.read_text(encoding="utf-8").splitlines()).run(args.report)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
