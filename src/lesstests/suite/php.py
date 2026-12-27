"""Record kernel calls or run an exact repair list with the project's PHPUnit or Pest."""

import argparse
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

from lesstests.privacy import private_file, write_private
from lesstests.repair.runner import RunStoppedError, refuse
from lesstests.suite.watch import EXCHANGES, MARKS, SuiteJoin


class PhpTests:
    """Match PHPUnit's JUnit cases with test windows, including individual data sets."""

    def __init__(self, arguments: list[str], *, pest: bool = False) -> None:
        """Keep the same configuration and test paths on every run.

        Raises:
            ValueError: If Pest would start parallel workers.
        """
        if pest and any(arg.split("=")[0] == "--parallel" or arg.startswith("-p") for arg in arguments):
            raise ValueError("Pest needs serial tests. Remove --parallel or -p.")
        self.arguments = arguments
        self.pest = pest

    @staticmethod
    def pattern(ids: list[str]) -> str:
        """Quote literal class, method and data set names as a complete PHPUnit filter.

        Returns:
            A delimited PCRE pattern.

        Raises:
            ValueError: If the list is empty, repeated or malformed.
        """
        names = []
        for test in ids:
            owner, _, name = test.partition("#")
            if not owner or not name or test.splitlines() != [test] or test.strip() != test:
                raise ValueError("Expected PHPUnit Class#method ids.")
            names.append(re.escape(owner.replace(".", "\\") + "::" + name))
        if not ids or len(names) != len(set(names)):
            raise ValueError("Expected a nonempty list of unique PHPUnit ids.")
        return r"~\A(?:" + "|".join(names) + r")\z~"

    @staticmethod
    def results(report: Path, code: int) -> dict[str, str]:
        """Read PHPUnit's own results in execution order.

        Returns:
            One outcome per reported case.

        Raises:
            ValueError: If a case is ambiguous or the process failed outside the tests.
            RunStoppedError: If PHPUnit left no complete XML.
        """
        outcomes: dict[str, str] = {}
        try:
            xml = ET.parse(report)
        except (FileNotFoundError, ET.ParseError) as error:
            raise RunStoppedError("Incomplete or invalid JUnit XML. Check the test log. Run PHPUnit again.") from error
        for case in xml.iter("testcase"):
            owner, name = case.get("classname"), case.get("name")
            test = f"{owner}#{name}"
            if not owner or not name or test in outcomes or test.splitlines() != [test] or test.strip() != test:
                raise ValueError("Expected unique PHPUnit class and method names on one line.")
            if case.find("failure") is not None or case.find("error") is not None:
                outcomes[test] = "failed"
            elif case.find("skipped") is not None:
                outcomes[test] = "skipped"
            else:
                outcomes[test] = "passed"
        if not outcomes or code not in (0, 1, 2) or bool(code) != ("failed" in outcomes.values()):
            raise ValueError("PHPUnit exit status and results disagree or no tests ran. Check the test log.")
        return outcomes

    def _run(self, folder: Path, ids: list[str] | None = None) -> tuple[Path, dict[str, str], int]:
        report = folder / "result.xml"
        env = os.environ.copy()
        command = ["php"]
        if ids is None or self.pest:
            extension = Path(__file__).with_name("plugin") / ("pest.php" if self.pest else "lesstests.php")
            command.extend(["-d", f"auto_prepend_file={extension}"])
        if ids is None:
            env["LESSTESTS_PHP_RUN"] = str(folder)
        else:
            env.pop("LESSTESTS_PHP_RUN", None)
        command.extend(["vendor/bin/pest" if self.pest else "vendor/bin/phpunit", "--log-junit", str(report)])
        if ids is not None:
            command.extend(["--filter", self.pattern(ids)])
        result = subprocess.run([*command, *self.arguments], env=env, check=False)
        return report, self.results(report, result.returncode), result.returncode

    def run(self, ids: list[str], report: Path) -> int:
        """Publish the native XML only after PHPUnit ran exactly the requested tests.

        Returns:
            The PHPUnit exit code.

        Raises:
            ValueError: If PHPUnit changed the list or order.
        """
        with TemporaryDirectory() as temp:
            xml, outcomes, code = self._run(Path(temp), ids)
            if list(outcomes) != ids:
                raise ValueError("PHPUnit ran a different list or order. Check the test paths, data sets and ordering.")
            with xml.open("rb") as source, private_file(report) as target:
                shutil.copyfileobj(source, target.buffer)
            return code

    def record(self, output: Path) -> int:
        """Match fixture boundaries with native results and join all recorded kernel calls.

        Returns:
            The PHPUnit exit code.

        Raises:
            ValueError: If the test windows and the XML cases differ.
        """
        output.mkdir(parents=True, exist_ok=False)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            _, outcomes, code = self._run(folder)
            expected = folder / "expected"
            if not expected.is_file() or expected.read_text() != str(len(outcomes)):
                raise ValueError("PHPUnit stopped early. Record all selected tests again without stopping on failure.")
            windows = (folder / "windows.jsonl").read_text(encoding="utf-8").splitlines()
            marks = []
            for test, line in zip(outcomes, windows, strict=True):
                row = json.loads(line)
                owner, _, name = test.partition("#")
                method = name if self.pest else name.partition(" ")[0]
                if row.pop("method") != owner.replace(".", "\\") + "::" + method:
                    raise ValueError("PHPUnit test windows and JUnit results disagree.")
                marks.append(json.dumps(dict(row, test=test, outcome=outcomes[test])) + "\n")
            write_private(output / MARKS, "".join(marks))
            calls = folder / EXCHANGES
            if not calls.exists():
                raise ValueError("No HTTP calls recorded. Check the Laravel or Symfony kernel listener.")
            with calls.open("rb") as source, private_file(output / EXCHANGES) as target:
                shutil.copyfileobj(source, target.buffer)
        join = SuiteJoin.read(output / MARKS)
        _, count = join.write(output)
        print(f"Recorded {count} requests in {len(outcomes)} {'Pest' if self.pest else 'PHPUnit'} tests.")
        if join.unanswered:
            print(f"{join.unanswered} with no answer. See {EXCHANGES}.")
        return code


def main() -> int:
    """Choose recording or exact replay and pass remaining arguments to PHPUnit.

    Returns:
        The PHPUnit exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="record into a new folder")
    mode.add_argument("--file", type=Path, help="run these PHPUnit ids in order")
    parser.add_argument("--report", type=Path, help="write the verified JUnit XML")
    parser.add_argument("--pest", action="store_true", help="use vendor/bin/pest in one process")
    parser.add_argument("phpunit", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        runner = PhpTests(args.phpunit[1:] if args.phpunit[:1] == ["--"] else args.phpunit, pest=args.pest)
        if args.out:
            if args.report:
                parser.error("--report needs --file")
            return runner.record(args.out)
        elif args.report is None:
            parser.error("--file needs --report")
        else:
            return runner.run(args.file.read_text(encoding="utf-8").splitlines(), args.report)
    except (OSError, ValueError, ET.ParseError) as error:
        refuse(parser, error, args.file is not None)


if __name__ == "__main__":
    raise SystemExit(main())
