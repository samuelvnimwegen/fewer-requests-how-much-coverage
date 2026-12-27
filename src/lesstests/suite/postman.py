"""Run a Postman collection with Newman and keep the requests of each item together."""

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

from lesstests.privacy import private_file, write_private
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
        with private_file(path, exclusive=True) as file:
            json.dump(self.collection, file, indent=2, ensure_ascii=False)

    @staticmethod
    def _reason(stderr: bytes, code: int) -> str:
        """Keep known reasons without disclosing paths, URLs or collection values in the error.

        Returns:
            A safe diagnostic.
        """
        text = stderr.decode("utf-8", errors="replace")
        if "Cannot find module 'newman'" in text:
            return "Newman is missing. Run npm install newman@6 in this project."
        reasons = (
            "could not load environment",
            "could not load globals",
            "iteration data could not be loaded",
            "collection could not be loaded",
            "No items ran",
            "Missing HTTP history",
            "Failure outside an item",
            "SyntaxError",
            "TypeError",
            "RangeError",
            "ReferenceError",
        )
        reason = next((message for message in reasons if message in text), f"node exited with code {code}")
        detail = re.search(r"\b(ENOENT|EACCES|EISDIR|ENOTDIR|ENOMEM|ETIMEDOUT|invalid JSON|Unexpected token)\b", text)
        return f"Newman stopped: {reason}" + (f" ({detail[0]})" if detail else "")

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
            raise ValueError(self._reason(result.stderr, result.returncode))
        return PostmanRun(self.tests, json.loads(result.stdout))


class PostmanRun:
    """Fold repeated visits into one test with the worst outcome and all its calls."""

    def __init__(self, tests: list[str], visits: list[dict[str, Any]]) -> None:
        """Keep first visit order and count assertions by item, iteration and visit."""
        self.omitted: Counter[str] = Counter()
        outcomes: dict[str, str] = {}
        self.checks: dict[str, list[list[int]]] = {}
        calls = []
        for visit in visits:
            test = tests[visit["position"]]
            self.checks.setdefault(test, []).append([visit["iteration"], visit["assertions"]])
            for row in visit["calls"]:
                if row.get("omitted"):
                    self.omitted[test] += 1
                calls.append(Call.from_dict(dict(row, test=test)))
            outcomes.setdefault(test, "passed")
            if visit.get("failed"):
                outcomes[test] = "failed"
            elif not visit.get("sent") and outcomes[test] != "failed":
                outcomes[test] = "skipped"
        unanswered = sum(call.status is None for call in calls)
        self.recording = SuiteRecording(list(outcomes), outcomes, calls, unanswered=unanswered)
        self.selected = tests

    def save(self, out: Path) -> None:
        """Write the normal recording and the check counts needed for repair."""
        self.recording.save(out / "suite.jsonl")
        write_private(out / "checks.json", json.dumps(self.checks, indent=2))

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
        with private_file(path) as output:
            ET.ElementTree(suite).write(output, encoding="unicode")
