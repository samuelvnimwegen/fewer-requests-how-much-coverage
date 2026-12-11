"""A suite that someone hands in from outside the tool, such as a blind model rewrite, and its manifest."""

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Self

from lesstests.arms.verdict import Verdict


class HandInError(ValueError):
    """A handed in suite is missing, or its manifest is wrong."""


class BlindLevel(StrEnum):
    """How sure the run is that the maker never saw a fault.

    `could not` means the maker had no way to read a fault. `did not` means an auditor read the session and found none.
    """

    COULD_NOT = "could not"
    DID_NOT = "did not"


class Origin(StrEnum):
    """Who knows a fault set. Only faults made here can decide a verdict, since no model trained on them."""

    MADE_HERE = "made here"
    PUBLIC = "public"


@dataclass(frozen=True, slots=True)
class SuiteSize:
    """The size of a suite as the size script of its kit counted it. Unknown parts are None.

    `tests` counts test functions or methods. `cases` counts what runs, so a parameterised test counts once per case.
    `long_lines` counts the lines over 140 characters, the limit of every K27 kit. `longest_line` is the longest line.
    The line length check uses `longest_line` where it is known. `kit_passed` is the verdict of the kit size script,
    which also checks rules the counts do not show, such as old test names. False there is a no.
    """

    tests: int | None
    cases: int | None = None
    lines: int | None = None
    long_lines: int | None = None
    longest_line: int | None = None
    kit_passed: bool | None = None


@dataclass(frozen=True, slots=True)
class SizeLimits:
    """The limits a rewritten suite was made under. `cases` is None where the design sets no case limit."""

    tests: int
    lines: int
    cases: int | None = None
    line_length: int = 140

    def allows(self, size: SuiteSize) -> Verdict:
        """Check a size against the limits.

        Returns:
            No when a known part breaks a limit, pending when a part is unknown, else yes.
        """
        parts = [("tests", size.tests, self.tests), ("lines", size.lines, self.lines)]
        parts += [("cases", size.cases, self.cases)] if self.cases is not None else []

        # Over zero means at least one line is too long. The kits count lines over 140 only, so a count decides no
        # other limit, while a known longest line decides any.
        over = size.long_lines if self.line_length == 140 else None
        over = over if size.longest_line is None else max(0, size.longest_line - self.line_length)
        parts.append((f"lines over {self.line_length} characters", over, 0))
        if broken := [name for name, value, limit in parts if value is not None and value > limit]:
            return Verdict(False, "over the limit of " + ", ".join(broken))
        if size.kit_passed is False:
            return Verdict(False, "the kit size script failed it")
        if unknown := [name for name, value, _ in parts if value is None]:
            return Verdict.pending("size not counted: " + ", ".join(unknown))
        return Verdict(True)


@dataclass(frozen=True, slots=True)
class FaultSetRef:
    """A fault set a suite may be scored on, with its origin and its maker."""

    name: str
    origin: Origin
    made_by: str


class _Fields:
    """Reads the fields of one JSON object and collects every problem instead of stopping at the first."""

    def __init__(self, raw: Any, where: str, problems: list[str]) -> None:
        self._raw, self._where, self.problems = raw if isinstance(raw, dict) else {}, where, problems
        if not isinstance(raw, dict):
            problems.append(f"{where} must be a JSON object")

    def get(self, key: str, kind: type, optional: bool = False) -> Any:
        value = self._raw.get(key)
        if value is None and optional:
            return None
        # A JSON true is also an int in Python, so a count must not be a bool.
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            self.problems.append(f"{self._where}.{key} must be {kind.__name__}, got {value!r}")
            return None
        if isinstance(value, int) and value < 0:
            self.problems.append(f"{self._where}.{key} must not be negative, got {value}")
            return None
        return value

    def choice[E: StrEnum](self, key: str, kind: type[E]) -> E | None:
        value = self._raw.get(key)
        if not isinstance(value, str) or value not in {item.value for item in kind}:
            options = " or ".join(repr(item.value) for item in kind)
            self.problems.append(f"{self._where}.{key} must be {options}, got {value!r}")
            return None
        return kind(value)

    def child(self, key: str) -> "_Fields":
        return _Fields(self._raw.get(key), f"{self._where}.{key}", self.problems)


@dataclass(frozen=True, slots=True)
class Manifest:
    """What a handed in suite is and how it may be scored."""

    system: str
    model: str
    run: int
    level: BlindLevel
    limits: SizeLimits
    size: SuiteSize
    fault_sets: tuple[FaultSetRef, ...]

    @classmethod
    def from_dict(cls, raw: Any) -> Self:
        """Read and check a manifest.

        Returns:
            The manifest.

        Raises:
            HandInError: Naming every problem found.
        """
        problems: list[str] = []
        fields = _Fields(raw, "manifest", problems)
        limits, size = fields.child("limits"), fields.child("size")
        length = limits.get("line_length", int, optional=True)
        bounds = (limits.get("tests", int), limits.get("lines", int), limits.get("cases", int, optional=True))
        keys = ("tests", "cases", "lines", "long_lines", "longest_line")
        counts = [size.get(key, int, optional=key != "tests") for key in keys]
        refs: list[tuple[Any, ...]] = []
        for index, item in enumerate(fields.get("fault_sets", list) or []):
            entry = _Fields(item, f"manifest.fault_sets[{index}]", problems)
            refs.append((entry.get("name", str), entry.choice("origin", Origin), entry.get("made_by", str)))
        if len({ref[0] for ref in refs}) != len(refs):
            problems.append("manifest.fault_sets names must be unique")
        found = (fields.get("system", str), fields.get("model", str), fields.get("run", int))
        level = fields.choice("level", BlindLevel)
        if problems or level is None:
            raise HandInError("The manifest is not valid:\n* " + "\n* ".join(problems))
        made = SizeLimits(*bounds, 140 if length is None else length)
        return cls(*found, level, made, SuiteSize(*counts), tuple(FaultSetRef(*ref) for ref in refs))


@dataclass(frozen=True, slots=True)
class HandedInSuite:
    """A folder with `manifest.json` and the suite itself in `suite/`."""

    folder: Path
    manifest: Manifest

    @classmethod
    def load(cls, folder: Path) -> Self:
        """Load a handed in folder and check it.

        Returns:
            The handed in suite.

        Raises:
            HandInError: If the folder, the manifest or the suite is missing, or the manifest is wrong.
        """
        path = folder / "manifest.json"
        if not path.is_file():
            raise HandInError(f"No manifest.json in {folder}")
        if not (folder / "suite").is_dir():
            raise HandInError(f"No suite/ folder in {folder}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise HandInError(f"{path} is not JSON: {error}") from error
        return cls(folder, Manifest.from_dict(raw))
