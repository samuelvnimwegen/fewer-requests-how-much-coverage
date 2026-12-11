"""Readers for the scores that the outside scorers of run K27 write, and for its run registry."""

import csv
import dataclasses
import json
import re
from pathlib import Path
from typing import Protocol, Self

from lesstests.arms.handin import BlindLevel, SuiteSize
from lesstests.arms.scoring import ArmKind, ArmScore


class ScoreReader(Protocol):
    """Reads the score folder of one suite into an arm score."""

    def read(self, folder: Path, kind: ArmKind) -> ArmScore:
        """Read one score folder.

        Returns:
            The score, named after the folder.
        """
        ...


class FastApiScore:
    """Reads `score.json` and `records.jsonl` of the K27 FastAPI scorer. Records say which fault was measured."""

    def read(self, folder: Path, kind: ArmKind) -> ArmScore:
        """Read one score folder.

        Returns:
            The score, named after the folder.
        """
        score = json.loads((folder / "score.json").read_text(encoding="utf-8"))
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

    def read(self, folder: Path, kind: ArmKind) -> ArmScore:
        """Read one score folder.

        Returns:
            The score, named after the folder.
        """
        summary = json.loads((folder / "SUMMARY.json").read_text(encoding="utf-8"))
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


class FineractScore:
    """Reads `fineract-summary.json` of the K27 Fineract scorer and the evidence folder it names, on its set `mutants`.

    By Ruling 9 of K27 a catch is a loose catch of either pass. The strict catches are kept beside them.
    """

    COUNT = re.compile(r"^\s+(methods|cases|lines)\s+(\d+)", re.MULTILINE)
    LONG = re.compile(r"^Line \d+ has (\d+) characters\.$", re.MULTILINE)

    # The scorer writes its summary only when an attempt ends, so a missing summary means the run is not scored yet.
    WAITING = {None: "run not scored yet", "incomplete": "the scoring attempt ended without a score"}

    def read(self, folder: Path, kind: ArmKind) -> ArmScore:
        """Read one run folder. A run whose healthy runs failed keeps its size and health but has no catches.

        Returns:
            The score, named after the folder. It says why it waits when the summary has no result.

        Raises:
            ValueError: If the summary is of another run, or its counts differ from its evidence.
        """
        path = folder / "fineract-summary.json"
        summary = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        if (state := summary.get("state")) not in ("scored", "healthy failed"):
            waiting = self.WAITING.get(state, f"the scorer says {state}")
            return ArmScore(folder.name, kind, SuiteSize(None), {}, waiting=waiting)
        if summary["run"] != folder.name:
            raise ValueError(f"{path} is the summary of {summary['run']}")
        evidence = folder / summary["evidence"]
        size = self._size(evidence / "size.txt", summary.get("size_pass"))
        passed, runs = self._healthy(evidence / "first")
        if passed != summary["healthy_passes"]:
            raise ValueError(f"{evidence} holds {passed} passed healthy runs, unlike {path}")
        if state != "scored":
            return ArmScore(folder.name, kind, size, {}, {}, passed, runs)
        strict, loose, missed = self._mutants(evidence, summary["denominator"])
        if (len(strict), len(loose)) != (summary["strict"], summary["loose"]):
            raise ValueError(f"{evidence} holds {len(strict)} strict and {len(loose)} loose catches, unlike {path}")
        sets, misses = {"mutants": frozenset(loose)}, {"mutants": frozenset(missed)}
        return ArmScore(folder.name, kind, size, sets, misses, passed, runs, strict={"mutants": frozenset(strict)})

    @staticmethod
    def _lines(path: Path) -> list[dict]:
        """Read a JSON lines file of the scorer.

        Returns:
            The rows, none when the file is missing.
        """
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        return [json.loads(line) for line in text.splitlines() if line.strip()]

    @classmethod
    def _healthy(cls, folder: Path) -> tuple[int, int]:
        """Count the healthy runs as the scorer does: a run passes when it has rows and every test passed.

        Returns:
            The passed runs and all runs.
        """
        runs = [cls._lines(path) for path in folder.glob("healthy-*.jsonl")]
        return sum(bool(rows) and all(row["verdict"] == "passed" for row in rows) for rows in runs), len(runs)

    @staticmethod
    def _strict(line: dict) -> bool:
        """Check the strict reading of K18: a test of the last attempt did not pass and ran the changed place.

        Returns:
            True when the mutant is a strict catch.
        """
        tests = line["attempts"][-1]["tests"] if line["status"] == "valid" and line["attempts"] else []
        return any(row["verdict"] not in ("passed", "not_run") and row.get("hit") for row in tests)

    @classmethod
    def _mutants(cls, evidence: Path, denominator: int) -> tuple[set[str], set[str], set[str]]:
        """Read the first pass and the second look with all tests at the strict misses of the first.

        Returns:
            The strict catches, the loose catches and the misses.

        Raises:
            ValueError: If the first pass does not hold every mutant once, or the second look misses a strict miss.
        """
        first, second = (cls._lines(evidence / part / "kills.jsonl") for part in ("first", "second"))
        ids = {line["id"] for line in first}
        if len(ids) != len(first) or len(ids) != denominator:
            raise ValueError(f"{evidence}/first holds {len(first)} lines on {len(ids)} mutants, not {denominator}")
        again = ids - {line["id"] for line in first if cls._strict(line)}
        if sorted(line["id"] for line in second) != sorted(again):
            raise ValueError(f"{evidence}/second does not hold the {len(again)} strict misses of the first pass once")
        lines = first + second
        strict = {line["id"] for line in lines if cls._strict(line)}
        loose = {line["id"] for line in lines if line["status"] == "valid" and line["killers"]}

        # A mutant that errored, crashed or was invalid in its last run was not measured, so it is no miss.
        last = {line["id"]: line["status"] for line in lines}
        missed = {mutant for mutant, status in last.items() if status in ("valid", "not_reached")} - loose
        return strict, loose, missed

    @classmethod
    def _size(cls, path: Path, passed: bool | None) -> SuiteSize:
        """Read what the kit size script printed for the run.

        Returns:
            The size. A part the script did not print is unknown.
        """
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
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

    def label(self, score: ArmScore) -> ArmScore:
        """Add the model, run number, level and any note of a blind run. Other arms come back unchanged.

        Returns:
            The labelled score.

        Raises:
            ValueError: If a blind run is not in the registry.
        """
        if score.kind is not ArmKind.BLIND:
            return score
        if (row := self._rows.get(score.name)) is None:
            raise ValueError(f"{score.name} is not in the registry")
        level = BlindLevel(row["level"])
        note = self.NOTES.get(row.get("state", ""))
        return dataclasses.replace(score, model=row["model"], run=int(row["run_number"]), level=level, note=note)
