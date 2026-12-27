"""Install the Go test hook, record handler calls or run a repair list in one Go package."""

import argparse
import json
import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from lesstests.privacy import private_file, write_private
from lesstests.repair.runner import JUnitReport, RunStoppedError, refuse
from lesstests.suite.plugin.lesstests_marks import valid_id


class GoTests:
    """One exact list of Go leaf tests with their full subtest paths."""

    def __init__(self, ids: list[str]) -> None:
        """Check the ids before starting Go.

        Raises:
            ValueError: If the list is empty, ambiguous or from another runner.
        """
        self.names = [test.removeprefix("go#") for test in ids]
        if (
            not ids
            or any(not test.startswith("go#Test") or not valid_id(test) for test in ids)
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("Expected a nonempty list of unique go#Test names.")
        self.parents = {prefix for name in self.names for prefix in self._prefixes(name)}
        if any("/" not in parent for parent in self.parents.intersection(self.names)):
            raise ValueError("Select Go leaf tests only. A selected path also names a parent.")

    @staticmethod
    def _prefixes(name: str) -> Iterable[str]:
        """List the possible parent names.

        Returns:
            Each prefix ending just before a slash.
        """
        return (name[: match.start()] for match in re.finditer("/", name))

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

    @staticmethod
    def _show(events: Iterable[str]) -> None:
        """Print the output of a failed run.

        Raises:
            ValueError: If the installed Go is too old.
        """
        text = "".join(json.loads(line).get("Output", "") for line in events)
        print(text, end="")
        if "flag provided but not defined: -shuffle" in text:
            raise ValueError("The installed Go is too old. Use Go 1.18 or newer. The go line in go.mod can stay.")

    @staticmethod
    def _overlay(path: Path, extra: list[Path]) -> str:
        helper = Path(__file__).with_name("plugin") / "serial.go"
        files = sorted({file.absolute() for file in [*Path.cwd().glob("*_test.go"), *extra]})
        if subprocess.run(["go", "run", helper, path, *files], check=False).returncode:
            raise ValueError("Could not build the serial Go overlay. Check --serial file names. It needs Go 1.17.")
        return f"-overlay={path}"

    @classmethod
    def record(cls, path: Path, pattern: str, serial: list[Path] | None = None) -> None:
        """Run one package and join named handler calls with the final Go test outcomes.

        Raises:
            FileExistsError: If the requested recording already exists.
            ValueError: If Go fails, tests overlap or the hook did not record a complete list.
        """
        from lesstests.suite.layout import Call, SuiteRecording

        if path.exists():
            raise FileExistsError(f"Choose a new recording file. {path} already exists.")
        command = ["go", "test", "-json", "-count=1", "-parallel=1", "-shuffle=off", "-run", pattern, "."]
        with TemporaryDirectory() as folder, TemporaryFile(mode="w+", encoding="utf-8") as events:
            log = Path(folder).resolve() / "calls.jsonl"
            env = dict(os.environ, LESSTESTS_GO_RECORD=str(log))
            env.pop("LESSTESTS_CONTROL_PORT", None)
            env.pop("LESSTESTS_GO_PICK", None)
            if serial is not None:
                command.insert(2, GoTests._overlay(Path(folder).resolve() / "overlay.json", serial))
            result = subprocess.run(command, env=env, stdout=events, check=False)
            events.seek(0)
            if result.returncode or not log.exists():
                GoTests._show(events)
                raise ValueError("Go failed or recorded no tests. Check the test log, --run and the lessTests hook.")
            ids: list[str] = []
            marked: set[str] = set()
            calls: list[Call] = []
            unanswered = 0
            owners: set[str] = set()
            with log.open(encoding="utf-8") as stream:
                for line in stream:
                    row = json.loads(line)
                    if "start" in row:
                        test = row["start"]
                        if test in marked:
                            raise ValueError(
                                f"Go test {test!r} was marked more than once. "
                                "Use defer lessTests(t)() once at the start of each leaf test. "
                                "Keep only lessTestsServeHTTP in a shared request helper."
                            )
                        marked.add(test)
                        ids.append(test)
                        continue
                    owners.add(row["test"])
                    if "error" in row:
                        unanswered += 1
                        row["status"] = None
                    calls.append(Call.from_dict(row))
            if not owners or not owners.issubset(marked):
                raise ValueError(
                    "Expected handler calls owned by marked tests. Check lessTests and lessTestsServeHTTP."
                )
            tests = cls(ids)
            results = tests._results(events, result.returncode, recording=True)
        outcomes = {"go#" + name: "passed" if results[name] == "pass" else "skipped" for name in tests.names}
        suite = SuiteRecording(ids, outcomes, calls, unanswered=unanswered)
        path.parent.mkdir(parents=True, exist_ok=True)
        with private_file(path, exclusive=True) as output:
            suite.write_head(output, len(calls))
            for call in calls:
                print(json.dumps(call.to_dict()), file=output)
        print(f"Recorded {len(calls)} calls from {len(ids)} marked Go tests in {path}.")
        if unanswered:
            print(f"{unanswered} with no answer.")

    def run(self, path: Path, serial: list[Path] | None = None) -> int:
        """Run the selected paths and verify which test bodies the hook entered.

        Returns:
            The Go exit code after the report is written.

        Raises:
            ValueError: If a test body is missing, extra or out of order.
        """
        command = ["go", "test", "-json", "-count=1", "-parallel=1", "-shuffle=off", "-run", self.pattern, "."]
        env = os.environ.copy()
        env.pop("LESSTESTS_GO_RECORD", None)
        env.pop("LESSTESTS_CONTROL_PORT", None)
        with TemporaryDirectory() as folder, TemporaryFile(mode="w+", encoding="utf-8") as events:
            pick = Path(folder) / "pick"
            write_private(pick, "\n" + "\n".join(self.names) + "\n")
            env["LESSTESTS_GO_PICK"] = str(pick.resolve())
            if serial is not None:
                command.insert(2, GoTests._overlay(Path(folder).resolve() / "overlay.json", serial))
            result = subprocess.run(command, env=env, stdout=events, check=False)
            events.seek(0)
            seen = pick.with_suffix(".seen")
            entered = seen.read_text(encoding="utf-8").splitlines() if seen.exists() else []
            tests = self._in_run_order(entered)
            fixed = serial is not None or tests is not self
            if result.returncode and 0 < len(entered) < len(tests.names) and entered == tests.names[: len(entered)]:
                tests._stopped(events, result.returncode, entered, path, serial=fixed)
                return result.returncode
            if entered != tests.names:
                GoTests._show(events)
                raise ValueError(
                    "Go entered a different test list or order. Check the hook and t.Parallel. Try --serial. "
                    "Go 1.17 cannot select several subtests. Use Go 1.18 or newer."
                )
            tests.report(events, result.returncode, path, serial=fixed)
            return result.returncode

    def _in_run_order(self, entered: list[str]) -> "GoTests":
        """Follow Go when only subtests changed places. A test table in a map has a new order in every run.

        Returns:
            The same tests in the order of this run, or this list if anything else differs.
        """
        order = list(dict.fromkeys([*entered, *self.names]))
        moved = {name.split("/")[0] for name, old in zip(order, self.names, strict=False) if name != old}
        groups = [[name.split("/")[0] for name in names] for names in (order, self.names)]
        if not moved or sorted(order) != sorted(self.names) or groups[0] != groups[1]:
            return self
        print(f"Go ran the subtests of {', '.join(sorted(moved))} in another order, as for a test table in a map.")
        return GoTests([f"go#{name}" for name in order])

    def _stopped(self, events: Iterable[str], code: int, entered: list[str], path: Path, serial: bool = False) -> None:
        """Report a panic, which ends the whole Go process. Repair can then look for a missing earlier test.

        Raises:
            RunStoppedError: If the last test that started did not fail.
        """
        results = GoTests([f"go#{name}" for name in entered])._results(events, code, serial=serial)
        last = entered[-1]
        if results[last] != "fail":
            raise RunStoppedError(
                "Go stopped before the end of the test list without a failed test. Check the test log."
            )
        late = len(self.names) - len(entered)
        tests = "test" if late == 1 else "tests"
        print(f"{last} failed and Go stopped there. {late} later {tests} did not run and count as failed.")
        outcomes = {"pass": "passed", "skip": "skipped"}
        JUnitReport(path).write((f"go#{name}", outcomes.get(results.get(name, ""), "failed")) for name in self.names)

    def _results(
        self, events: Iterable[str], code: int, recording: bool = False, serial: bool = False
    ) -> dict[str, str]:
        wanted = set(self.names)
        started: set[str] = set()
        parents: set[str] = set()
        results: dict[str, str] = {}
        for line in events:
            event = json.loads(line)
            name, action = event.get("Test", ""), event["Action"]
            if (recording or serial) and action == "pause":
                raise ValueError("Go called t.Parallel. Try --serial or include the helper file after --serial.")
            if action == "output" and not recording:
                print(event["Output"], end="")
            if action not in ("run", "pass", "fail", "skip"):
                continue
            if action == "run":
                if name in started:
                    raise ValueError(f"Go ran {name!r} more than once.")
                # A slash can be part of a sibling name. A parent is still running when its child starts.
                if name in wanted:
                    parents.update(p for p in self._prefixes(name) if p in started and p not in results)
                started.add(name)
            else:
                if name in results:
                    raise ValueError(f"Duplicate Go result for {name!r}.")
                results[name] = action

        for name in results.keys() - wanted - parents - {""}:
            if results[name] != "skip":
                raise ValueError(f"Go ran an unexpected test {name!r}. Check subtest paths.")
        completed = [name for name in results if name in wanted]
        if completed != self.names or started != results.keys() - {""}:
            raise RunStoppedError("Go did not finish the exact test list in order. Check t.Parallel and subtest names.")
        failed = {name for name in self.names if results[name] == "fail"}
        if code != int(bool(failed)) or results.get("") != ("fail" if failed else "pass"):
            raise ValueError("Go package result does not match the selected tests. Check TestMain and the test log.")
        for parent in self.parents - wanted:
            if results.get(parent) == "fail" and not any(name.startswith(parent + "/") for name in failed):
                raise ValueError(f"Go parent {parent!r} failed outside the selection.")

        return results

    def report(self, events: Iterable[str], code: int, path: Path, serial: bool = False) -> None:
        """Use completed Go results for repair without relying on event timestamps."""
        results = self._results(events, code, serial=serial)
        outcomes = {"pass": "passed", "skip": "skipped", "fail": "failed"}
        JUnitReport(path).write((f"go#{name}", outcomes[results[name]]) for name in self.names)


def main() -> None:
    """Install the Go hook or write a JUnit report for repair.

    Raises:
        SystemExit: If a selected test failed or the run cannot be verified.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", metavar="PACKAGE", help="create lesstests_test.go in this package")
    mode.add_argument("--record", type=Path, help="record direct handler calls in a new suite.jsonl")
    parser.add_argument("--run", help="Go test name pattern for --record")
    parser.add_argument(
        "--serial",
        nargs="*",
        type=Path,
        metavar="FILE",
        help="omit standalone Parallel calls in test files and optional extra files",
    )
    mode.add_argument("--file", type=Path, help="ordered list of Go test ids")
    parser.add_argument("--report", type=Path, help="write the JUnit XML report here")
    args = parser.parse_args()
    try:
        if args.serial is not None and args.install is not None:
            parser.error("--serial needs --record or --file")
        if args.run is not None and args.record is None:
            parser.error("--run needs --record")
        if args.record is not None:
            GoTests.record(args.record, args.run or ".", args.serial)
        elif args.install is not None:
            GoTests.install(args.install, Path("lesstests_test.go"))
        elif args.report is None:
            parser.error("--file needs --report")
        else:
            tests = GoTests(args.file.read_text(encoding="utf-8").splitlines())
            if code := tests.run(args.report, args.serial):
                raise SystemExit(code)
    except (OSError, ValueError) as error:
        refuse(parser, error, args.file is not None)


if __name__ == "__main__":
    main()
