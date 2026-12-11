"""A suite that someone hands in from outside the tool, such as a blind model rewrite, and its manifest."""

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Self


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
    """The size of a suite as the size script of its kit counted it. Unknown parts are None."""

    tests: int
    lines: int | None = None
    longest_line: int | None = None


@dataclass(frozen=True, slots=True)
class SizeLimits:
    """The limits a rewritten suite was made under."""

    tests: int
    lines: int
    line_length: int = 140

    def allows(self, size: SuiteSize) -> bool | None:
        """Check a size against the limits.

        Returns:
            False when a known part breaks a limit, None when a part is unknown, else True.
        """
        if size.tests > self.tests or any(
            known is not None and known > limit
            for known, limit in ((size.lines, self.lines), (size.longest_line, self.line_length))
        ):
            return False
        return None if size.lines is None or size.longest_line is None else True


@dataclass(frozen=True, slots=True)
class FaultSetRef:
    """A fault set a suite may be scored on, with its origin and its maker."""

    name: str
    origin: Origin
    made_by: str

    @property
    def decides(self) -> bool:
        """Whether this set may decide a verdict."""
        return self.origin is Origin.MADE_HERE


class _Fields:
    """Reads the fields of one JSON object and collects every problem instead of stopping at the first."""

    def __init__(self, raw: Any, where: str, problems: list[str]) -> None:
        self._raw = raw if isinstance(raw, dict) else {}
        self._where = where
        self.problems = problems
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
        if value not in {item.value for item in kind}:
            options = " or ".join(repr(item.value) for item in kind)
            self.problems.append(f"{self._where}.{key} must be {options}, got {value!r}")
            return None
        return kind(value)

    def child(self, key: str) -> "_Fields":
        return _Fields(self._raw.get(key), f"{self._where}.{key}", self.problems)


@dataclass(frozen=True, slots=True)
class Manifest:
    """What a handed in suite is and how it may be scored.

    `tests` lists the test ids a Java runner needs, like `pets.PetTest#create`. `target` is the folder of the project
    copy the suite goes into, like `src/test/java/blind`.
    """

    system: str
    model: str
    run: int
    level: BlindLevel
    limits: SizeLimits
    size: SuiteSize
    fault_sets: tuple[FaultSetRef, ...]
    tests: tuple[str, ...] = ()
    target: str | None = None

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
        made = (
            limits.get("tests", int),
            limits.get("lines", int),
            limits.get("line_length", int, optional=True) or 140,
            size.get("tests", int),
            size.get("lines", int, optional=True),
            size.get("longest_line", int, optional=True),
        )
        sets = fields.get("fault_sets", list) or []
        refs = []
        for index, item in enumerate(sets):
            entry = _Fields(item, f"manifest.fault_sets[{index}]", problems)
            refs.append((entry.get("name", str), entry.choice("origin", Origin), entry.get("made_by", str)))
        names = [ref[0] for ref in refs]
        if len(set(names)) != len(names):
            problems.append("manifest.fault_sets names must be unique")
        tests = fields.get("tests", list, optional=True) or []
        if not all(isinstance(test, str) for test in tests):
            problems.append("manifest.tests must hold test ids as text")
        found: tuple[Any, ...] = (
            fields.get("system", str),
            fields.get("model", str),
            fields.get("run", int),
            fields.choice("level", BlindLevel),
            fields.get("target", str, optional=True),
        )
        if problems:
            raise HandInError("The manifest is not valid:\n* " + "\n* ".join(problems))
        system, model, run, level, target = found
        return cls(
            system,
            model,
            run,
            level,
            SizeLimits(*made[:3]),
            SuiteSize(*made[3:]),
            tuple(FaultSetRef(*ref) for ref in refs),
            tuple(tests),
            target,
        )


@dataclass(frozen=True, slots=True)
class HandedInSuite:
    """A folder with `manifest.json` and the suite itself in `suite/`."""

    folder: Path
    manifest: Manifest

    MANIFEST = "manifest.json"
    SUITE = "suite"

    @classmethod
    def load(cls, folder: Path) -> Self:
        """Load a handed in folder and check it.

        Returns:
            The handed in suite.

        Raises:
            HandInError: If the folder, the manifest or the suite is missing, or the manifest is wrong.
        """
        path = folder / cls.MANIFEST
        if not path.is_file():
            raise HandInError(f"No {cls.MANIFEST} in {folder}")
        if not (folder / cls.SUITE).is_dir():
            raise HandInError(f"No {cls.SUITE}/ folder in {folder}")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise HandInError(f"{path} is not JSON: {error}") from error
        manifest = Manifest.from_dict(raw)
        if manifest.tests and len(manifest.tests) != manifest.size.tests:
            raise HandInError(f"The manifest lists {len(manifest.tests)} tests but counts {manifest.size.tests}")
        return cls(folder, manifest)

    @property
    def suite(self) -> Path:
        """The folder that holds the suite."""
        return self.folder / self.SUITE

    @property
    def name(self) -> str:
        """Name the run like `petstore-opus-2`."""
        return f"{self.manifest.system}-{self.manifest.model}-{self.manifest.run}"
