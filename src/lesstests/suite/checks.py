"""Read the checks found by looks for one recording."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from lesstests.coverage.traffic import Item
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.replay import Probe
from lesstests.suite.routes import RouteShapes


@dataclass(frozen=True)
class CheckedAnswers:
    """The distinct response changes that failed each test, without the run and answer numbers."""

    per_test: dict[str, frozenset[Item]]

    @classmethod
    def read(cls, path: Path, source: Path, recording: SuiteRecording) -> Self:
        """Check that the file belongs to this recording and names possible edits.

        Returns:
            The additional items to require in the pick.

        Raises:
            ValueError: If the file is invalid or belongs to another recording.
        """
        data = json.loads(path.read_text(encoding="utf-8"))
        with source.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if not isinstance(data, dict) or data.get("recording_sha256") != digest:
            raise ValueError("Use --looks with the exact recording that produced looks.json.")
        rows = data.get("tests")
        if not isinstance(rows, dict) or set(rows) != set(recording.tests):
            raise ValueError("The tests in --looks do not match the recording.")
        shapes = RouteShapes.learn(recording.calls)
        items = {}
        for test, calls in recording.by_test.items():
            row = rows[test]
            if not isinstance(row, dict) or not isinstance(row.get("checks"), list):
                raise ValueError("Expected checks for every test in --looks.")
            if not row["checks"]:
                continue
            if row.get("reason") != "" or not calls or not recording.passed(test):
                raise ValueError("The --looks file includes a check for an excluded test.")
            possible = {}
            found = set()
            for check in row["checks"]:
                if not isinstance(check, dict) or type(check.get("answer")) is not int:
                    raise ValueError("Expected an answer number for every check in --looks.")
                index = check["answer"] - 1
                if not 0 <= index < len(calls):
                    raise ValueError("An answer in --looks is outside its test.")
                if index not in possible:
                    call = calls[index]
                    possible[index] = {
                        cls._item(change.to_dict())
                        for group in Probe.groups(index, shapes.operation(call), call)
                        for change in group.changes
                    }
                item = cls._item(check)
                if item not in possible[index]:
                    raise ValueError("A change in --looks does not match the recorded answer.")
                found.add(item)
            items[test] = frozenset(found)
        return cls(items)

    @staticmethod
    def _item(row: dict[str, Any]) -> Item:
        """Keep paths and commands distinct even if they contain separators.

        Returns:
            The item shared by tests that failed on the same change.

        Raises:
            ValueError: If the row lacks a field or its types are invalid.
        """
        try:
            operation, status, command, path, change = (
                row[k] for k in ("operation", "status", "command", "path", "change")
            )
            if isinstance(operation, str) and type(status) is int and isinstance(change, str):
                return ("check", operation, str(status), json.dumps(command), json.dumps(path), change)
        except KeyError as error:
            raise ValueError("A change in --looks is missing a field.") from error
        raise ValueError("Invalid change in --looks.")
