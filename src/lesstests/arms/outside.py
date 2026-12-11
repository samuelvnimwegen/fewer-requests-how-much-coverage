"""Readers for the scores that the outside scorers of run K27 write, and for its run registry."""

import csv
import dataclasses
import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar, Protocol, Self

from lesstests.arms.handin import BlindLevel, SuiteSize
from lesstests.arms.scoring import ArmKind, ArmScore


class ScoreReader(Protocol):
    """Reads the score folder of one suite into an arm score. `PUBLISHED` names the file a scored run has."""

    PUBLISHED: ClassVar[str]

    def read(self, folder: Path, kind: ArmKind, faults: Mapping[str, frozenset[str]] | None = None) -> ArmScore:
        """Read one score folder. `faults` holds the fault ids of each set the study names.

        Returns:
            The score, named after the folder.
        """
        ...


class FastApiScore:
    """Reads `score.json` and `records.jsonl` of the K27 FastAPI scorer. Records say which fault was measured."""

    PUBLISHED: ClassVar[str] = "score.json"

    def read(self, folder: Path, kind: ArmKind, faults: Mapping[str, frozenset[str]] | None = None) -> ArmScore:
        """Read one score folder.

        Returns:
            The score, named after the folder.

        Raises:
            ValueError: If the score names another run.
        """
        score = json.loads((folder / "score.json").read_text(encoding="utf-8"))
        if score.get("name") != folder.name:
            raise ValueError(f"{folder / 'score.json'} is the score of {score.get('name')!r}, not of {folder.name}")
        size = score.get("size") or {}
        found = SuiteSize(size.get("methods"), size.get("cases"), size.get("lines"), longest_line=size.get("longest"))
        caught: dict[str, set[str]] = {}
        missed: dict[str, set[str]] = {}
        for line in (folder / "records.jsonl").read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            if record["measured"]:
                # Runs over a fault list are keyed by their place, like `004_M0001`. Wrong answers use the bare id.
                fault = re.sub(r"^\d{3}_", "", record["key"]) if record["set"] != "wrong_answers" else record["key"]
                (caught if record["caught"] else missed).setdefault(record["set"], set()).add(fault)
            caught.setdefault(record["set"], set())
        healthy, harmless = (score["sets"].get(name) for name in ("healthy", "harmless"))
        runs = (healthy["measured"] - healthy["caught"], healthy["measured"]) if healthy else (None, None)
        alarms = (harmless["caught"], harmless["measured"]) if harmless else (None, None)
        sets = {name: frozenset(ids) for name, ids in caught.items() if name not in ("healthy", "harmless")}
        missing = {name: frozenset(missed.get(name, ())) for name in sets}
        return ArmScore(folder.name, kind, found, sets, missing, *runs, *alarms)


class BookerScore:
    """Reads `SUMMARY.json` and the records in `mutants/` of the K27 Booker scorer, on its one set `mutants`."""

    PUBLISHED: ClassVar[str] = "SUMMARY.json"

    def read(self, folder: Path, kind: ArmKind, faults: Mapping[str, frozenset[str]] | None = None) -> ArmScore:
        """Read one score folder.

        Returns:
            The score, named after the folder.

        Raises:
            ValueError: If the summary names another run.
        """
        summary = json.loads((folder / "SUMMARY.json").read_text(encoding="utf-8"))
        if summary.get("run") != folder.name:
            raise ValueError(f"{folder / 'SUMMARY.json'} is the summary of {summary.get('run')!r}, not {folder.name}")
        size = summary["size"]
        records = [json.loads(path.read_text(encoding="utf-8")) for path in (folder / "mutants").glob("*.json")]

        # A record of an earlier version of the suite stays on disk, so only records of this suite count.
        records = [record for record in records if record["digest"] == summary["digest"]]
        found = SuiteSize(size["tests"], summary["tests_at_run_time"], size["lines"], len(size["long_lines"]))

        # A catch by a container timeout alone shows no failed test and no error, so it stays unmeasured.
        caught = frozenset(r["mutant"] for r in records if r["caught"] and r["caught_by_real_failure"])
        missed = frozenset(r["mutant"] for r in records if not r["caught"])
        runs = summary["healthy_clean_runs"], summary["healthy_runs"]
        return ArmScore(folder.name, kind, found, {"mutants": caught}, {"mutants": missed}, *runs)


@dataclasses.dataclass(frozen=True, slots=True)
class FineractCatches:
    """The catches of one Fineract run on both passes and on the first alone, its misses and unknown strict results."""

    strict: frozenset[str]
    loose: frozenset[str]
    missed: frozenset[str]
    first_strict: frozenset[str]
    first_loose: frozenset[str]
    strict_unknown: frozenset[str]

    def counts(self) -> dict[str, int]:
        """Count the catches under the names the summary of the scorer gives them.

        Returns:
            The four counts.
        """
        return {name: len(getattr(self, name)) for name in ("first_strict", "first_loose", "strict", "loose")}


class FineractScore:
    """Reads a K27 Fineract run on its set `mutants`. By Ruling 9 a catch is a loose catch of either pass."""

    COUNT = re.compile(r"^\s+(methods|cases|lines)\s+(\d+)", re.MULTILINE)
    LONG = re.compile(r"^Line \d+ has (\d+) characters\.$", re.MULTILINE)
    PUBLISHED: ClassVar[str] = "fineract-summary.json"

    # The scorer writes its summary only when an attempt ends, so only a missing summary means the run is not scored
    # yet. It writes no state but these three.
    MISSING = "run not scored yet"
    INCOMPLETE = "the scoring attempt ended without a score"
    STATES = ("incomplete", "healthy failed", "scored")

    # Every status a line of the K5 engine can have.
    STATUSES = ("valid", "not_reached", "invalid", "crash", "error")

    # The K18 scorer runs all three healthy runs before it can report that they failed.
    HEALTHY = 3

    def read(self, folder: Path, kind: ArmKind, faults: Mapping[str, frozenset[str]] | None = None) -> ArmScore:
        """Read one run folder. A run whose healthy runs failed keeps its size and health but has no catches.

        Returns:
            The score, named after the folder. It says why it waits when the run has no score yet.

        Raises:
            ValueError: If the study names no set `mutants`, or the summary differs from the run or its evidence.
        """
        if (ruled := (faults or {}).get("mutants")) is None:
            raise ValueError(f"{folder}: a Fineract score needs the fault set mutants in the study")
        path = folder / self.PUBLISHED
        if not path.is_file():
            return ArmScore(folder.name, kind, SuiteSize(None), {}, waiting=self.MISSING)
        summary = self._summary(path, folder)
        if (state := summary["state"]) == "incomplete":
            return ArmScore(folder.name, kind, SuiteSize(None), {}, waiting=self.INCOMPLETE)
        evidence = folder / summary["evidence"]
        size = self._size(evidence / "size.txt", self._field(path, summary, "size_pass", bool))
        passed, said = self._healthy(evidence / "first"), self._field(path, summary, "healthy_passes", int)
        if passed != said or (passed == self.HEALTHY) != (state == "scored"):
            raise ValueError(f"{evidence} holds {passed} passed healthy runs, unlike {path} that says {state}")
        if state != "scored":
            return ArmScore(folder.name, kind, size, {}, {}, passed, self.HEALTHY)
        if (denominator := self._field(path, summary, "denominator", int)) != len(ruled):
            raise ValueError(f"{path} counts {denominator} mutants, the study rules {len(ruled)}")
        catches = self._mutants(evidence, ruled)
        if (found := catches.counts()) != {name: self._field(path, summary, name, int) for name in found}:
            shown = ", ".join(f"{count} {name.replace('_', ' ')}" for name, count in found.items())
            raise ValueError(f"{evidence} holds {shown} catches, unlike {path}")
        sets, misses, strict = {"mutants": catches.loose}, {"mutants": catches.missed}, {"mutants": catches.strict}
        unknown = {"mutants": catches.strict_unknown}
        return ArmScore(
            folder.name, kind, size, sets, misses, passed, self.HEALTHY, strict=strict, strict_unknown=unknown
        )

    @classmethod
    def _summary(cls, path: Path, run: Path) -> dict:
        """Read a published summary and tie it to its run and to the copy in its evidence folder.

        Returns:
            The summary.

        Raises:
            ValueError: If it names another run, an unknown state or no evidence folder of the run, or its copy differs.
        """
        summary = cls._json(path)
        if not isinstance(summary, dict) or summary.get("run") != run.name:
            found = summary.get("run") if isinstance(summary, dict) else summary
            raise ValueError(f"{path} is the summary of {found!r}, not of {run.name}")
        if summary.get("state") not in cls.STATES:
            raise ValueError(f"{path} has the state {summary.get('state')!r}, not one of {', '.join(cls.STATES)}")
        name = summary.get("evidence")
        if not isinstance(name, str) or name not in {child.name for child in run.iterdir() if child.is_dir()}:
            raise ValueError(f"{path} names {name!r}, which is no evidence folder of the run")

        # The scorer writes the same summary into its evidence folder first, so a copied or edited summary differs.
        copy = run / summary["evidence"] / "summary.json"
        if not copy.is_file() or cls._json(copy) != summary:
            raise ValueError(f"{copy} is not the same as {path}")
        return summary

    @staticmethod
    def _json(path: Path) -> object:
        """Read one JSON file of the scorer.

        Returns:
            The value.

        Raises:
            ValueError: If the file is not JSON.
        """
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"{path} is not JSON: {error}") from error

    @staticmethod
    def _field[T](path: Path, summary: dict, name: str, kind: type[T]) -> T:
        """Take one field of a summary.

        Returns:
            The value.

        Raises:
            ValueError: If the field is missing or has another type.
        """
        value = summary.get(name)

        # A bool is an int in Python, so True must not pass as a count of 1.
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise ValueError(f"{path} has no {kind.__name__} {name}, it has {value!r}")
        return value

    @staticmethod
    def _lines(path: Path) -> list[dict]:
        """Read a JSON lines file of the scorer.

        Returns:
            The rows, none when the file is missing.

        Raises:
            ValueError: If a line is not a JSON object.
        """
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        try:
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        except json.JSONDecodeError as error:
            raise ValueError(f"{path} has a line that is not JSON: {error}") from error
        if not all(isinstance(row, dict) for row in rows):
            raise ValueError(f"{path} has a line that is not a JSON object")
        return rows

    @classmethod
    def _healthy(cls, folder: Path) -> int:
        """Count the healthy runs as the scorer does: a run passes when it has rows and every test passed.

        Returns:
            The passed runs.

        Raises:
            ValueError: If a log of the three healthy runs is missing, or a row has no verdict.
        """
        paths = [folder / f"healthy-{run}.jsonl" for run in range(1, cls.HEALTHY + 1)]
        if lost := [path.name for path in paths if not path.is_file()]:
            raise ValueError(f"{folder} lacks the healthy logs {', '.join(lost)}")
        runs = [cls._lines(path) for path in paths]
        if not all(isinstance(row.get("verdict"), str) for rows in runs for row in rows):
            raise ValueError(f"{folder} has a healthy row without a verdict")
        return sum(bool(rows) and all(row["verdict"] == "passed" for row in rows) for rows in runs)

    @classmethod
    def _shaped(cls, line: dict) -> bool:
        """Check that a kill table line has the fields and a status the K5 engine writes.

        Returns:
            True when it has them.
        """
        attempts = line.get("attempts")
        if line.get("status") not in cls.STATUSES or not isinstance(line.get("id"), str):
            return False
        if not isinstance(line.get("killers"), list) or not isinstance(attempts, list):
            return False
        tests = [attempt.get("tests") if isinstance(attempt, dict) else None for attempt in attempts]
        rows = [row if isinstance(row, dict) else {} for found in tests if isinstance(found, list) for row in found]
        typed = all(isinstance(row.get("verdict"), str) and isinstance(row.get("hit"), bool) for row in rows)
        return typed and all(isinstance(found, list) for found in tests)

    @staticmethod
    def _strict(line: dict) -> bool:
        """Check the strict reading of K18: a test of the last attempt did not pass and ran the changed place.

        Returns:
            True when the mutant is a strict catch.
        """
        tests = line["attempts"][-1]["tests"] if line["status"] == "valid" and line["attempts"] else []
        return any(row["verdict"] not in ("passed", "not_run") and row["hit"] for row in tests)

    @staticmethod
    def _loose(line: dict) -> bool:
        """Check the loose reading of K18: a test failed or errored while the mutant was on.

        Returns:
            True when the mutant is a loose catch.
        """
        return line["status"] == "valid" and bool(line["killers"])

    @classmethod
    def _mutants(cls, evidence: Path, ruled: frozenset[str]) -> FineractCatches:
        """Read the first pass and the second look with all tests at the strict misses of the first.

        Returns:
            The catches and the misses.

        Raises:
            ValueError: If a line is not one the K5 engine writes, the first pass does not hold each ruled mutant
                once, or the second look misses a strict miss.
        """
        first, second = (cls._lines(evidence / part / "kills.jsonl") for part in ("first", "second"))
        if odd := [line for line in first + second if not cls._shaped(line)]:
            raise ValueError(f"{evidence} has a kill line the K5 engine does not write: {str(odd[0])[:120]}")
        ids = {line["id"] for line in first}
        if len(ids) != len(first) or ids != ruled:
            raise ValueError(f"{evidence}/first holds {len(first)} lines on {len(ids)} mutants, not the ruled list")
        first_strict = frozenset(line["id"] for line in first if cls._strict(line))
        if sorted(line["id"] for line in second) != sorted(again := ids - first_strict):
            raise ValueError(f"{evidence}/second does not hold the {len(again)} strict misses of the first pass once")
        lines = first + second
        loose = frozenset(line["id"] for line in lines if cls._loose(line))

        # A mutant that errored, crashed or was invalid in its last run was not measured, so it is no miss. Strict
        # reads only that last run, so its strict result is not known even when an earlier pass caught it loosely.
        last = {line["id"]: line["status"] for line in lines}
        measured = frozenset(mutant for mutant, status in last.items() if status in ("valid", "not_reached"))
        strict = frozenset(line["id"] for line in lines if cls._strict(line))
        first_loose = frozenset(line["id"] for line in first if cls._loose(line))
        unknown = frozenset(last) - measured - strict
        return FineractCatches(strict, loose, measured - loose, first_strict, first_loose, unknown)

    @classmethod
    def _size(cls, path: Path, passed: bool) -> SuiteSize:
        """Read what the kit size script printed for the run.

        Returns:
            The size. A part the script did not print is unknown.

        Raises:
            ValueError: If the file is missing, since the scorer writes it before anything else.
        """
        if not path.is_file():
            raise ValueError(f"{path} is missing")
        text = path.read_text(encoding="utf-8")
        counts = {name: int(value) for name, value in cls.COUNT.findall(text)}
        long = [int(width) for width in cls.LONG.findall(text)]

        # The script prints the limits line only after it checked every line, so long lines are known only then.
        known = "Limits are" in text
        return SuiteSize(
            counts.get("methods"),
            counts.get("cases"),
            counts.get("lines"),
            len(long) if known else None,
            max(long) if long else None,
            passed,
        )


@dataclasses.dataclass(frozen=True, slots=True)
class RegisteredRun:
    """Who one blind run is by the registry. Where a row exists, it is the one source of model, run and level."""

    name: str
    model: str
    run: int
    level: BlindLevel
    note: str | None = None

    def check(self, entry: Mapping[str, object]) -> None:
        """Check what a score entry repeats of this run. Models compare without regard to case.

        Raises:
            ValueError: If the entry gives another kind, model or run than the registry.
        """
        known = {"kind": ArmKind.BLIND.value, "model": self.model.lower(), "run": self.run}
        for key, value in known.items():
            given = entry.get(key, value)
            if (given.lower() if key == "model" and isinstance(given, str) else given) != value:
                raise ValueError(f"Score entry {self.name}, field {key}: the registry gives {value!r}, not {given!r}")

    def label(self, score: ArmScore) -> ArmScore:
        """Give a score of this run the model, run number, level and note of the registry.

        Returns:
            The labelled score.
        """
        return dataclasses.replace(score, model=self.model, run=self.run, level=self.level, note=self.note)


class Registry:
    """The run registry of K27, a TSV file with the model, run number, level and state of every blind run."""

    # By Ruling 7 of K27 the director collected this suite at the limit after one pass. A reader may leave it out.
    NOTES = {"collected-no-done": "collected at the limit, one pass"}

    def __init__(self, rows: dict[str, dict[str, str]]) -> None:
        """Keep the rows by run id."""
        self._rows = rows

    @classmethod
    def load(cls, path: Path) -> Self:
        """Read `REGISTRY.tsv`.

        Returns:
            The registry.
        """
        with path.open(encoding="utf-8", newline="") as stream:
            return cls({row["run_id"]: row for row in csv.DictReader(stream, delimiter="\t")})

    def find(self, name: str, system: str) -> RegisteredRun | None:
        """Look up one run of `system` by the name of its folder.

        Returns:
            The run, or None when the registry has no row for it.

        Raises:
            ValueError: If the registry has the run on another codebase.
        """
        if (row := self._rows.get(name)) is None:
            return None
        if row["codebase"] != system:
            raise ValueError(f"Score entry {name}: the registry has a {row['codebase']} run, the study is of {system}")
        note = self.NOTES.get(row.get("state", ""))
        return RegisteredRun(name, row["model"], int(row["run_number"]), BlindLevel(row["level"]), note)
