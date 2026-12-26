"""Record or check ordered, self contained folders in a Bruno collection."""

import argparse
import http.client
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory


class Flow:
    """One top level folder whose requests share one Bruno process."""

    def __init__(self, name: str) -> None:
        """Find the request files before running any scripts.

        Raises:
            ValueError: If the folder cannot be run as one complete flow.
        """
        folder = Path(name)
        if (
            not name
            or name.startswith((".", "-"))
            or name != folder.name
            or name.strip() != name
            or not name.isprintable()
            or folder.is_symlink()
            or not folder.is_dir()
        ):
            raise ValueError(f"Expected a direct Bruno folder name, got {name!r}.")
        self.name = name
        self.files: set[str] = set()
        for path in folder.iterdir():
            if path.is_dir() or path.is_symlink() or path.suffix in (".yml", ".yaml"):
                raise ValueError(f"Use a flat folder of .bru requests. Check {path}.")
            if path.suffix == ".bru" and path.name != "folder.bru":
                self.files.add(path.as_posix())
        if not self.files:
            raise ValueError(f"No .bru requests found in {name!r}.")

    def mark(self, port: int, step: str) -> None:
        """Wait for the local control server to accept a folder boundary.

        Raises:
            ValueError: If the server refuses a mark.
        """
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            client.request("POST", "/" + step, ("bruno#" + self.name).encode())
            if client.getresponse().status != 204:
                raise ValueError(f"Control rejected /{step} for {self.name!r}. Check watch and discard the run.")
        finally:
            client.close()

    def run(self, api: str) -> bool:
        """Run this folder once using Bruno's own sequence and variable handling.

        Returns:
            Whether the complete flow passed.
        """
        with TemporaryDirectory() as folder:
            xml = Path(folder).resolve() / "bruno.xml"
            command = ["bru", "run", self.name, "--env-var", f"api={api}", "--reporter-junit", str(xml)]
            result = subprocess.run(command, check=False)
            return self.passed(xml, result.returncode)

    def passed(self, xml: Path, code: int) -> bool:
        """Verify request membership and combine the assertion results for a single folder.

        Returns:
            True when the CLI and the report both say the flow passed.

        Raises:
            ValueError: If requests or results are missing, repeated, skipped or inconsistent.
        """
        suites = ET.parse(xml).findall("testsuite")
        files = [suite.get("file") for suite in suites]
        if len(files) != len(self.files) or set(files) != self.files:
            raise ValueError(f"Bruno did not run every request in {self.name!r} exactly once. Check the sequence.")
        count = 0
        failed = False
        for suite in suites:
            cases = suite.findall("testcase")
            if suite.get("skipped") != "0" or suite.get("tests") != str(len(cases)):
                raise ValueError(f"Skipped or incomplete Bruno request in {self.name!r}.")
            count += len(cases)
            for case in cases:
                red = case.find("failure") is not None or case.find("error") is not None
                if case.find("skipped") is not None or case.get("status") != ("fail" if red else "pass"):
                    raise ValueError(f"Skipped or inconsistent assertion in {self.name!r}.")
                failed |= red
            for kind in ("failure", "error"):
                if suite.get(kind + "s") != str(len(suite.findall(f"testcase/{kind}"))):
                    raise ValueError(f"Inconsistent Bruno result counts in {self.name!r}.")
        if not count or code != int(failed):
            raise ValueError(f"No checks or conflicting exit status for {self.name!r}. Check the Bruno log.")
        return not failed


class Bruno:
    """An ordered list of independent Bruno flows in the current collection."""

    def __init__(self, api: str, ids: list[str]) -> None:
        """Validate all the ids before the first request.

        Raises:
            ValueError: If the collection or list is invalid.
        """
        if not Path("bruno.json").is_file():
            raise ValueError("Run from the collection folder containing bruno.json.")
        if not ids or len(ids) != len(set(ids)) or any(not name.startswith("bruno#") for name in ids):
            raise ValueError("Expected a nonempty list of unique bruno#folder ids.")
        self.api = api
        self.flows = [Flow(name.removeprefix("bruno#")) for name in ids]

    def run(self, control: int | None = None, report: Path | None = None) -> bool:
        """Mark complete flows for watch or write one JUnit case per flow for repair.

        Returns:
            Whether all flows passed.
        """
        suite = ET.Element("testsuite")
        for flow in self.flows:
            if control is not None:
                flow.mark(control, "start")
            passed = flow.run(self.api)
            if control is not None:
                flow.mark(control, "passed" if passed else "failed")
            case = ET.SubElement(suite, "testcase", classname="bruno", name=flow.name)
            if not passed:
                ET.SubElement(case, "failure")
        if report is not None:
            ET.ElementTree(suite).write(report, encoding="utf-8")
        return suite.find("testcase/failure") is None


def main() -> None:
    """Run the Bruno collection helper.

    Raises:
        SystemExit: If a flow failed.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", required=True, help="value for the Bruno variable api")
    parser.add_argument("--control", type=int, help="local control port from watch")
    parser.add_argument("--file", type=Path, help="ordered list of bruno#folder ids")
    parser.add_argument("--report", type=Path, help="JUnit XML file for repair")
    parser.add_argument("folders", nargs="*", help="top level folders in run order")
    args = parser.parse_args()
    try:
        if args.control is not None:
            if args.file or args.report or not args.folders or not 1 <= args.control <= 65535:
                parser.error("Use --control PORT with a list of folders to record.")
            ids = ["bruno#" + folder for folder in args.folders]
        else:
            if not args.file or not args.report or args.folders:
                parser.error("Use --file and --report together for repair.")
            ids = args.file.read_text(encoding="utf-8").splitlines()
        if not Bruno(args.api, ids).run(args.control, args.report):
            raise SystemExit(1)
    except (OSError, ValueError, ET.ParseError, http.client.HTTPException) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
