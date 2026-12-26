"""Export only omissions that have a witness for every recorded item."""

import json
import re
from collections import Counter
from pathlib import Path

from lesstests.privacy import private_file
from lesstests.suite.pick import SuitePicker
from lesstests.suite.watch import EXCHANGES, MARKS, SuiteJoin


class DailyPick:
    """A pick for future runs with no request data."""

    def __init__(self, folder: Path, kept: list[str]) -> None:
        """Read the same test windows for both source hashes and request ownership.

        Raises:
            ValueError: If the recording lacks hashes or the pick does not match.
        """
        join = SuiteJoin.read(folder / MARKS)
        counts = Counter(mark.test for mark in join.marks)
        self.sources = {
            mark.test: mark.source
            if counts[mark.test] == 1 and isinstance(mark.source, str) and re.fullmatch("[a-f0-9]{64}", mark.source)
            else None
            for mark in join.marks
        }
        if not any(self.sources.values()):
            raise ValueError("Record again with LESSTESTS_SOURCES=1 using a supported runner.")
        if not kept or set(kept).difference(self.sources):
            raise ValueError("Give a nonempty --kept list from the same recording.")
        self.recorded = join.marks[0].start_ns // 10**9
        picker = SuitePicker(join.recording(folder / EXCHANGES))
        owners = {}
        for test in kept:
            if self.sources[test] and test in picker.per_test:
                for item in picker.per_test[test].items:
                    owners.setdefault(item, test)
        self.dropped: dict[str, list[str]] = {}
        for test in set(picker.tests).difference(kept):
            items = picker.per_test[test].items
            if self.sources[test] and items and items <= owners.keys():
                self.dropped[test] = sorted({owners[item] for item in items})

    def save(self, path: Path) -> None:
        """Write a new file without overwriting an earlier pick."""
        plan = {"version": 1, "recorded": self.recorded, "sources": self.sources, "dropped": self.dropped}
        with private_file(path, exclusive=True) as file:
            print(json.dumps(plan, indent=1, sort_keys=True), file=file)
