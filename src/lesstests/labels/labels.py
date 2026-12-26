"""The hand labels of one suite: the label of each test, and the distinct fault a test shows."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self


class LabelError(ValueError):
    """A labels file that breaks its rules or does not fit the suite."""

    def __init__(self, *problems: str) -> None:
        """Name every problem in one message."""
        super().__init__("The labels file has problems:\n" + "\n".join(f"  {problem}" for problem in problems))


@dataclass(frozen=True, slots=True)
class Label:
    """What a person said about one test, and the fault the test shows under each grouping."""

    label: str
    faults: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LabelScore:
    """What a set of tests keeps of the labels."""

    kept: int
    faults: dict[str, int]
    labelled: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        """Turn the score into JSON friendly data.

        Returns:
            The tests kept, the distinct faults per grouping, the tests per label and the tests without a label.
        """
        return {
            "kept": self.kept,
            "faults": dict(self.faults),
            "labelled": dict(self.labelled),
            "unlabelled": self.kept - sum(self.labelled.values()),
        }


class LabelFile:
    """Hand labels for the tests of one suite.

    Every labelled test carries one label. A label listed as a fault label marks a real fault of the service, and a
    test with such a label names the distinct fault it shows, once per grouping. A test without an entry has no label.
    """

    _KEYS = frozenset({"about", "fault_labels", "groupings", "tests"})
    _TEST_KEYS = frozenset({"label", "faults", "note"})

    def __init__(
        self, fault_labels: Sequence[str], groupings: Sequence[str], tests: Mapping[str, Label], digest: str = ""
    ) -> None:
        """Keep the labels. `digest` is the sha256 hash of the file they came from.

        Raises:
            LabelError: If the labels break a rule. The message names every break.
        """
        self.fault_labels = tuple(fault_labels)
        self.groupings = tuple(groupings)
        self.digest = digest
        self._tests = dict(tests)
        if problems := list(self._problems()):
            raise LabelError(*problems)
        others = sorted({label.label for label in self._tests.values()} - set(self.fault_labels))
        self.labels = (*self.fault_labels, *others)

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read and check a labels file.

        Returns:
            The labels.

        Raises:
            LabelError: If the file is not JSON of the right shape, names a test twice or breaks a rule.
        """
        data = path.read_bytes()
        try:
            raw = json.loads(data, object_pairs_hook=cls._no_repeats)
        except json.JSONDecodeError as error:
            raise LabelError(f"{path} is not JSON: {error}") from error
        return cls.from_dict(raw, hashlib.sha256(data).hexdigest())

    @classmethod
    def from_dict(cls, raw: Any, digest: str = "") -> Self:
        """Read labels from parsed JSON.

        Returns:
            The labels.

        Raises:
            LabelError: If a part has the wrong shape or the labels break a rule.
        """
        if problems := list(cls._shape_problems(raw)):
            raise LabelError(*problems)
        tests = {test: Label(entry.get("label", ""), entry.get("faults", {})) for test, entry in raw["tests"].items()}
        return cls(raw["fault_labels"], raw["groupings"], tests, digest)

    @property
    def tests(self) -> list[str]:
        """The ids of the labelled tests, sorted."""
        return sorted(self._tests)

    def require(self, known: Iterable[str]) -> None:
        """Check that every labelled test is a test of the suite.

        Raises:
            LabelError: If a labelled test is not among `known`.
        """
        if unknown := sorted(set(self._tests) - set(known)):
            raise LabelError(*(f"`{test}` has a label but is not a test of the suite" for test in unknown))

    def shows_fault(self, test: str) -> bool:
        """Tell whether a test carries a fault label.

        Returns:
            True when its label marks a real fault.
        """
        return test in self._tests and self._tests[test].label in self.fault_labels

    def score(self, tests: Iterable[str]) -> LabelScore:
        """Count what a set of tests keeps. A fault counts once however many kept tests show it.

        Returns:
            The score of the set.
        """
        kept = set(tests)
        found = [self._tests[test] for test in kept if test in self._tests]
        counts = Counter(label.label for label in found)
        faults = {
            grouping: len({label.faults[grouping] for label in found if label.faults}) for grouping in self.groupings
        }
        return LabelScore(len(kept), faults, {label: counts[label] for label in self.labels})

    @staticmethod
    def _no_repeats(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        # The JSON reader would silently keep the last of two entries for one test.
        repeated = sorted(name for name, count in Counter(name for name, _ in pairs).items() if count > 1)
        if repeated:
            raise LabelError("these are named twice: " + ", ".join(repeated))
        return dict(pairs)

    @classmethod
    def _shape_problems(cls, raw: Any) -> Iterator[str]:
        if not isinstance(raw, dict):
            yield "the file must hold one JSON object"
            return
        yield from (f"unknown key `{key}`" for key in sorted(set(raw) - cls._KEYS))
        for key in ("fault_labels", "groupings"):
            if not cls._all_text(raw.get(key), list):
                yield f"`{key}` must be a list of names"
        if not isinstance(raw.get("tests"), dict):
            yield "`tests` must be an object with one entry per labelled test"
            return
        for test, entry in raw["tests"].items():
            if not isinstance(entry, dict):
                yield f"`{test}` must be an object"
            elif set(entry) - cls._TEST_KEYS:
                yield f"`{test}` has the unknown key `{sorted(set(entry) - cls._TEST_KEYS)[0]}`"
            elif not isinstance(entry.get("label", ""), str) or not cls._all_text(entry.get("faults", {}), dict):
                yield f"`{test}` needs a label as text and faults as an object of grouping and fault id"

    @staticmethod
    def _all_text(value: Any, kind: type) -> bool:
        values = value.values() if isinstance(value, dict) else value
        return isinstance(value, kind) and all(isinstance(item, str) for item in values)

    def _problems(self) -> Iterator[str]:
        for key, names in (("fault_labels", self.fault_labels), ("groupings", self.groupings)):
            if not names or "" in names or len(set(names)) != len(names):
                yield f"`{key}` needs at least one name, and every name once"
        for test, label in sorted(self._tests.items()):
            if not label.label:
                yield f"`{test}` has no label" + (" but names a fault" if label.faults else "")
            elif label.label not in self.fault_labels:
                if label.faults:
                    yield f"`{test}` names a fault but its label {label.label} marks no real fault"
            else:
                for grouping in sorted(set(self.groupings) - {name for name, fault in label.faults.items() if fault}):
                    yield f"`{test}` has the label {label.label} and names no fault under grouping `{grouping}`"
                for grouping in sorted(set(label.faults) - set(self.groupings)):
                    yield f"`{test}` names a fault under the unknown grouping `{grouping}`"
