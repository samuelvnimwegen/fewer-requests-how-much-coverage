"""Export only omissions that have a witness for every recorded item."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from lesstests.privacy import private_file
from lesstests.suite.daily_plan import DailyPlan
from lesstests.suite.plugin.lesstests_marks import OpenedFiles
from lesstests.suite.watch import EXCHANGES, LAYOUT, MARKS, SuiteJoin

if TYPE_CHECKING:
    from lesstests.suite.pick import Pick, SuitePicker


class DailyItems:
    """The exact item numbers and test positions of one reduction."""

    @staticmethod
    def direct(layout: Path) -> dict[str, Any]:
        """Read source hashes carried by an in process recording.

        Returns:
            The direct header or an empty mapping for joined recordings.

        Raises:
            ValueError: If the sources do not match or two recordings share a folder.
        """
        with layout.open(encoding="utf-8") as file:
            head = json.loads(next((line for line in file if line.strip()), "{}"))
        if isinstance(head, dict) and head.get("complete", True) is not True:
            raise ValueError("The recording is incomplete. Record the full suite again.")
        if not isinstance(head, dict) or "sources" not in head:
            return {}
        if any((layout.parent / name).exists() for name in (MARKS, EXCHANGES)):
            raise ValueError("Keep the in process recording in a separate folder from marks and exchanges.")
        if (
            not isinstance(head["sources"], dict)
            or list(head["sources"]) != head.get("tests")
            or type(head.get("recorded")) is not int
            or head["recorded"] <= 0
        ):
            raise ValueError("Invalid in process sources. Record again with LESSTESTS_SOURCES=1.")
        return head

    @classmethod
    def available(cls, layout: Path) -> bool:
        """Check for a suite with source hashes.

        Returns:
            Whether the recording can support a daily plan.
        """
        marks = layout.parent / MARKS
        if layout.name != LAYOUT:
            return False
        if cls.direct(layout):
            return True
        if not marks.is_file() or not (layout.parent / EXCHANGES).is_file():
            return False
        with marks.open("rb") as file:
            return any(b'"source"' in line for line in file)

    @staticmethod
    def _digest(layout: Path, tests: list[str], rows: dict[str, Any]) -> str:
        digest = hashlib.sha256(json.dumps([tests, rows], sort_keys=True).encode())
        paths = (layout,) if DailyItems.direct(layout) else (layout, layout.parent / MARKS, layout.parent / EXCHANGES)
        for path in paths:
            with path.open("rb") as file:
                digest.update(hashlib.file_digest(file, "sha256").digest())
        return digest.hexdigest()

    @classmethod
    def evidence(cls, layout: Path, picker: "SuitePicker", picks: list["Pick"]) -> dict[str, Any]:
        """Number the items once without saving URLs or response values.

        Returns:
            The items and picks in recording order with a checksum of the inputs.
        """
        tests = picker.recording.tests
        positions = {test: i for i, test in enumerate(tests)}
        numbers = {item: i for i, item in enumerate(sorted(picker.target.items))}
        rows = {
            "items": [
                sorted(numbers[item] for item in picker.per_test[test].items) if test in picker.per_test else []
                for test in tests
            ],
            "picks": [[positions[test] for test in pick.tests] for pick in picks],
        }
        return {**rows, "sha256": cls._digest(layout, tests, rows)}

    @classmethod
    def read(cls, pick: Path, folder: Path, tests: list[str], kept: list[str]) -> dict[str, set[int]]:
        """Check the recording and allow repair to add tests to an original pick.

        Returns:
            The exact item numbers per test.

        Raises:
            ValueError: If the evidence is missing, changed or for a different pick.
        """
        try:
            rows = json.loads((pick / "reduction.json").read_text(encoding="utf-8"))["daily"]
            if not isinstance(rows, dict) or rows.pop("sha256") != cls._digest(folder / LAYOUT, tests, rows):
                raise ValueError
            reached = {test: set(items) for test, items in zip(tests, rows["items"], strict=True)}
            selected = set(kept)
            if any(group and all(tests[i] in selected for i in group) for group in rows["picks"]):
                return reached
        except (OSError, KeyError, TypeError, IndexError, ValueError) as error:
            raise ValueError(
                f"Daily items are missing or stale in {pick}, please run reduce again with the same options."
            ) from error
        raise ValueError("Give --kept a full pick from --pick, including any tests added by repair.")


class DailyPick:
    """A pick for future runs with no request data."""

    def __init__(self, folder: Path, kept: list[str], pick: Path | None = None) -> None:
        """Read the source hashes for the recording that supplied the item numbers.

        Raises:
            ValueError: If the recording lacks hashes, was not joined again or does not match the pick.
        """
        join = None
        if head := DailyItems.direct(folder / LAYOUT):
            self.recorded = head["recorded"]
            sources = head["sources"]
            self.opened = head.get("opened", {})
        else:
            if not (folder / MARKS).is_file():
                raise ValueError("Missing marks or in process hashes. Record again with LESSTESTS_SOURCES=1.")
            try:
                join = SuiteJoin.read(folder / MARKS)
            except (TypeError, KeyError) as error:
                raise ValueError("Invalid marks. Record again.") from error
            marks = join.marks
            self.opened = join.opened
            counts = Counter(mark.test for mark in marks)
            sources = {mark.test: mark.source if counts[mark.test] == 1 else None for mark in marks}
            self.recorded = marks[0].start_ns // 10**9 if marks else 0
        self.sources = {
            test: value if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) else None
            for test, value in sources.items()
        }
        if OpenedFiles.rule in self.opened and not any(self.sources.values()):
            files = sorted({unquote(test.partition("#")[2].split("/")[0]) for test in self.sources})
            raise ValueError(
                "No test can stay out, since each test file has an import that lesstests cannot follow, such as "
                f"require(name) or an alias of the settings. Write its path out. Files: {', '.join(files[:5])}"
            )
        if not any(self.sources.values()):
            raise ValueError("Record again with LESSTESTS_SOURCES=1 using a supported runner.")
        if not kept or set(kept).difference(self.sources):
            raise ValueError("Give a nonempty --kept list from the same recording.")
        reached = DailyItems.read(pick or folder / "pick", folder, list(self.sources), kept)
        if join and not join.made(folder):
            raise ValueError(f"{LAYOUT} does not match {MARKS} and {EXCHANGES}. Run join and reduce again.")
        owners = {}
        for test in kept:
            if self.sources[test]:
                for item in reached[test]:
                    owners.setdefault(item, test)
        self.dropped: dict[str, list[str]] = {}
        for test in reached.keys() - set(kept):
            items = reached[test]
            if self.sources[test] and items and items <= owners.keys():
                self.dropped[test] = sorted({owners[item] for item in items})

    def save(self, path: Path, workdays: int | None = None) -> None:
        """Write a new file without overwriting an earlier pick."""
        plan = {"version": 1, "recorded": self.recorded, "sources": self.sources, "dropped": self.dropped}
        if workdays:
            plan |= {"version": 2, "rotate": workdays}
        if self.opened:
            plan["opened"] = self.opened
        with private_file(path, exclusive=True) as file:
            print(DailyPlan.encode(plan), file=file)
