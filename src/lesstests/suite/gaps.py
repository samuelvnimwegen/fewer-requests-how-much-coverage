"""Find documented API items a passing suite never reached."""

import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from lesstests.api_traffic.api_specification import METHODS
from lesstests.privacy import message
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.openapi import OpenApiRoutes

type Item = tuple[str, str, str]


class GapReport:
    """Compare documented choices with calls from passing and other tests."""

    def __init__(self, recording: SuiteRecording, routes: OpenApiRoutes) -> None:
        """Collect each documented item once and keep exceptions by call number.

        Raises:
            ValueError: If a test has no valid outcome or a declaration cannot be read.
        """
        self.unowned = recording.unowned
        self.unchecked_host = routes.unchecked_host
        if not routes.document:
            raise ValueError("Gaps need routes with their source document.")
        self.document = routes.document
        try:
            items = self._items()
        except (KeyError, AttributeError, TypeError, IndexError) as error:
            raise ValueError("Check the parameters and responses in --openapi.") from error
        reached: dict[Item, set[str]] = defaultdict(set)
        self.exceptions: dict[str, list[dict[str, Any]]] = {"unmatched": [], "undocumented_status": []}
        for number, call in enumerate(recording.calls, 1):
            outcome = recording.outcomes.get(call.test)
            if outcome not in ("passed", "failed", "skipped"):
                raise ValueError("Expected passed, failed or skipped for each recorded test.")
            detail = {"call": number, "outcome": outcome, "status": call.status}
            operation = routes.matched.get(number)
            if operation is None:
                self.exceptions["unmatched"].append(detail)
                continue
            reached["operation", operation, ""].add(outcome)
            for name, _ in call.query:
                if ("query", operation, name) in items:
                    reached["query", operation, name].add(outcome)
            if call.status is None:
                continue
            for code in (str(call.status), f"{call.status // 100}XX", "default"):
                if ("status", operation, code) in items:
                    reached["status", operation, code].add(outcome)
                    break
            else:
                self.exceptions["undocumented_status"].append({**detail, "operation": operation})

        self.rows: dict[str, dict[str, Any]] = {
            kind: {"documented": 0, "passed": 0, "only_nonpassing": [], "never": []}
            for kind in ("operation", "status", "query")
        }
        for item in sorted(items):
            kind, operation, value = item
            row = self.rows[kind]
            row["documented"] += 1
            entry = {"operation": operation, **({kind: value} if value else {})}
            if "passed" in reached[item]:
                row["passed"] += 1
            elif reached[item]:
                row["only_nonpassing"].append({**entry, "outcomes": sorted(reached[item])})
            else:
                row["never"].append(entry)

    def _items(self) -> set[Item]:
        items = set()
        for path, entry in self.document["paths"].items():
            if not path.startswith("/"):
                continue
            if "$ref" in entry:
                raise ValueError("Inline referenced path definitions before running gaps.")
            for method in METHODS:
                if method not in entry:
                    continue
                op = entry[method]
                if "$ref" in op:
                    raise ValueError("Inline referenced operation definitions before running gaps.")
                name = f"{method.upper()} {path}"
                items.add(("operation", name, ""))
                responses = op.get("responses", {})
                if not isinstance(responses, dict):
                    raise ValueError("Expected a mapping of responses in --openapi.")
                for status in map(str, responses):
                    if status.startswith("x-"):
                        continue
                    if not re.fullmatch(r"default|[1-5](?:[0-9]{2}|XX)", status):
                        raise ValueError("Expected a status code, a range such as 4XX or default in --openapi.")
                    items.add(("status", name, status))
                for param in [*entry.get("parameters", []), *op.get("parameters", [])]:
                    if query := self._query(param):
                        items.add(("query", name, query))
        return items

    def _query(self, param: dict[str, Any]) -> str | None:
        visited = set()
        while "$ref" in param:
            ref = param["$ref"]
            if not ref.startswith("#/") or ref in visited:
                raise ValueError("Expected a local parameter reference without a cycle in --openapi.")
            visited.add(ref)
            current: Any = self.document
            for key in unquote(ref[2:]).split("/"):
                if isinstance(current, list) and re.fullmatch("0|[1-9][0-9]*", key):
                    current = current[int(key)]
                elif isinstance(current, dict):
                    current = current[key.replace("~1", "/").replace("~0", "~")]
                else:
                    raise ValueError("Check the local parameter reference in --openapi.")
            param = current
        if param["in"] != "query":
            return None
        name = param["name"]
        if not isinstance(name, str) or not name:
            raise ValueError("Expected a query parameter name in --openapi.")
        return name

    def write(self, path: Path, *, show: bool = False) -> None:
        """Create a private report and print counts without URLs or test names."""
        counts = {"unowned": self.unowned, "unchecked_host": self.unchecked_host}
        with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
            json.dump({**self.rows, **self.exceptions, **counts}, stream, indent=2)
        print("Item | Documented | Passed | Failed or skipped only | Never")
        print("---|---:|---:|---:|---:")
        for kind, row in self.rows.items():
            print(kind, row["documented"], row["passed"], len(row["only_nonpassing"]), len(row["never"]), sep=" | ")
        for kind, calls in self.exceptions.items():
            passing = sum(call["outcome"] == "passed" for call in calls)
            print(f"{kind} calls: {passing} from passing tests, {len(calls) - passing} from other tests.")
        if self.unowned:
            print(f"Ignored {self.unowned} calls outside tests.")
        if self.unchecked_host:
            print(f"Matched {self.unchecked_host} calls without checking the host.")
        if self.exceptions["unmatched"]:
            print("Check the API description and --base-path before treating unmatched calls as missing tests.")
        print(f"Details in {path}")
        if not show:
            print("Use --show to list items no test reached. Keep names out of public logs.")
            return
        lines = [entry["operation"] for entry in self.rows["operation"]["never"]]
        details = [
            (entry["operation"], kind, entry[kind])
            for kind in ("status", "query")
            for entry in self.rows[kind]["never"]
        ]
        lines.extend(
            f"{op}  {kind} {value}" for op, kind, value in sorted(details, key=lambda x: (x[0], x[1] == "query"))
        )
        for line in lines[:40]:
            print("".join(c if c.isprintable() else ascii(c)[1:-1] for c in message(line)))
        if len(lines) > 40:
            print(f"and {len(lines) - 40} more, see {path.name}")
