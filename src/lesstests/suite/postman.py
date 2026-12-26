"""Run a Postman collection with Newman and keep the requests of each item together."""

import argparse
import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import quote

from lesstests.repair.runner import JUnitIds
from lesstests.suite.layout import Call, SuiteRecording


class PostmanCollection:
    """A filtered copy of a Postman collection, with ids taken from the original tree."""

    def __init__(self, path: Path, kept: Path | None) -> None:
        """Read a collection and retain the selected items in their original folders.

        Raises:
            ValueError: If the collection or the selection is invalid.
        """
        raw = json.loads(path.read_text("utf-8-sig"))
        if not isinstance(raw, dict) or "info" not in raw:
            raise ValueError("Expected a Postman collection with info and item")
        self.tests: list[str] = []
        self.wanted = None if kept is None else set(kept.read_text("utf-8").split())
        self.collection = dict(raw, item=self._items(raw.get("item"), ""))
        if self.wanted is not None and self.wanted.difference(self.tests):
            raise ValueError("Unknown or disabled item in --kept. Use the original collection.")
        if not self.tests:
            raise ValueError("No enabled request items selected")

    def _items(self, items: Any, parent: str) -> list[dict[str, Any]]:
        """Filter children without changing the enclosing scripts, variables or auth.

        Returns:
            The selected children.

        Raises:
            ValueError: If a folder or request is malformed.
        """
        if not isinstance(items, list):
            raise ValueError("Expected an item list in each Postman folder")
        selected = []
        for number, item in enumerate(items, 1):
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise ValueError("Expected a named Postman item")
            if item.get("disabled"):
                continue
            name = f"{parent}/{number}:{quote(item['name'], safe='')}"
            if "item" in item:
                children = self._items(item["item"], name)
                if children:
                    selected.append(dict(item, item=children))
                continue
            request = item.get("request")
            if not isinstance(request, dict | str):
                raise ValueError("Expected a Postman request or folder")
            if isinstance(request, dict) and request.get("disabled"):
                continue
            test = f"postman#{name}"
            if self.wanted is None or test in self.wanted:
                self.tests.append(test)
                selected.append(item)
        return selected

    def export(self, path: Path) -> None:
        """Write a runnable copy without overwriting an existing file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as file:
            json.dump(self.collection, file, indent=2, ensure_ascii=False)

    def run(self, **options: Any) -> "PostmanRun":
        """Start the Newman reporter in the current project.

        Returns:
            The visits in execution order.

        Raises:
            ValueError: If Newman could not complete the run.
        """
        settings = {key: value for key, value in options.items() if value is not None}
        result = subprocess.run(
            ["node", Path(__file__).with_name("newman.cjs")],
            input=json.dumps(dict(settings, collection=self.collection), default=str).encode(),
            capture_output=True,
        )
        if result.returncode or not result.stdout:
            raise ValueError(
                "Newman could not finish. Check the collection, data files and local npm install newman@6."
            )
        return PostmanRun(self.tests, json.loads(result.stdout))


class PostmanRun:
    """Fold repeated visits into one test with the worst outcome and all its calls."""

    def __init__(self, tests: list[str], visits: list[dict[str, Any]]) -> None:
        """Keep first visit order and count assertions by item, iteration and visit.

        Raises:
            ValueError: If a request body cannot be recorded.
        """
        outcomes: dict[str, str] = {}
        self.checks: dict[str, list[list[int]]] = {}
        calls = []
        for visit in visits:
            if visit.get("unsupported"):
                raise ValueError("Recording supports raw and URL encoded request bodies only")
            test = tests[visit["position"]]
            self.checks.setdefault(test, []).append([visit["iteration"], visit["assertions"]])
            calls.extend(Call.from_dict(dict(row, test=test)) for row in visit["calls"])
            outcomes.setdefault(test, "passed")
            if visit.get("failed"):
                outcomes[test] = "failed"
            elif not visit.get("sent") and outcomes[test] != "failed":
                outcomes[test] = "skipped"
        self.recording = SuiteRecording(list(outcomes), outcomes, calls)
        self.selected = tests

    def save(self, out: Path) -> None:
        """Write the normal recording and the check counts needed for repair."""
        self.recording.save(out / "suite.jsonl")
        (out / "checks.json").write_text(json.dumps(self.checks, indent=2), "utf-8")

    def report(self, path: Path, checks: Path) -> None:
        """Write JUnit cases for repair, including items a script jumped over.

        Raises:
            ValueError: If the original run has no counts for a selected test.
        """
        expected = json.loads(checks.read_text("utf-8"))
        suite = ET.Element("testsuite", name="postman")
        for test in self.selected:
            if test not in expected:
                raise ValueError("Missing selected test in --checks. Use checks.json from the full run.")
            group, name = JUnitIds().case(test)
            case = ET.SubElement(suite, "testcase", classname=group, name=name)
            if self.recording.outcomes.get(test) == "failed":
                ET.SubElement(case, "failure")
            elif not self.recording.passed(test) or self.checks[test] != expected[test]:
                ET.SubElement(case, "skipped", message="Item skipped or visits or assertion counts changed")
        ET.ElementTree(suite).write(path, encoding="utf-8")


class PostmanCommand:
    """Record, check or export a Postman collection."""

    name = "postman"
    help = "record Postman items with Newman or export a picked collection"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare the original collection, the selection and the Newman inputs."""
        parser.add_argument("--collection", type=Path, required=True, help="original Postman collection JSON")
        parser.add_argument("--kept", type=Path, help="list of items from reduce or repair")
        parser.add_argument("--environment", type=Path, help="Postman environment JSON")
        parser.add_argument("--globals", type=Path, help="Postman globals JSON")
        parser.add_argument("--data", type=Path, help="Newman iteration data in CSV or JSON")
        parser.add_argument("--iterations", type=int, help="number of Newman iterations")
        parser.add_argument("--checks", type=Path, help="checks.json of the full run for repair")
        output = parser.add_mutually_exclusive_group(required=True)
        output.add_argument("--out", type=Path, help="record a run in this folder")
        output.add_argument("--report", type=Path, help="run the pick and write JUnit XML for repair")
        output.add_argument("--export", type=Path, help="write the pick as a new collection without running it")

    def run(self, args: argparse.Namespace) -> None:
        """Run Newman or write the smaller collection.

        Raises:
            ValueError: If the output mode lacks an input or the iteration count is invalid.
        """
        if args.report and not args.checks:
            raise ValueError("Give --checks from the full run with --report")
        if (args.report or args.export) and not args.kept:
            raise ValueError("Give --kept to check or export a pick")
        if args.iterations is not None and args.iterations < 1:
            raise ValueError("--iterations must be positive")
        collection = PostmanCollection(args.collection, args.kept)
        if args.export:
            collection.export(args.export)
            return
        run = collection.run(
            environment=args.environment,
            globals=args.globals,
            iterationData=args.data,
            iterationCount=args.iterations,
        )
        if args.report:
            run.report(args.report, args.checks)
        else:
            run.save(args.out)
        recording = run.recording
        passed = sum(recording.passed(test) for test in recording.tests)
        print(f"{len(recording.tests)} items ({passed} passed), {len(recording.calls)} answered requests.")
