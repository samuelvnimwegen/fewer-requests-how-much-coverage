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
        longest, limit = size.get("longest"), (size.get("limits") or {}).get("longest")

        # The kit reports only the longest line, so a long line counts as one.
        long_lines = None if longest is None or limit is None else int(longest > limit)
        found = SuiteSize(size.get("methods"), size.get("cases"), size.get("lines"), long_lines)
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
        ids = {w: frozenset(r["mutant"] for r in records if r["caught"] == w) for w in (True, False)}
        runs = summary["healthy_clean_runs"], summary["healthy_runs"]
        return ArmScore(folder.name, kind, found, {"mutants": ids[True]}, {"mutants": ids[False]}, *runs)


class FineractScore:
    """Stands in for the reader of the K27 Fineract scores, which do not exist yet."""

    def read(self, folder: Path, kind: ArmKind) -> ArmScore:
        """Refuse, since there is no format to read yet.

        Raises:
            ValueError: Always.
        """
        raise ValueError(f"{folder}: no reader yet for Fineract scores")


class Registry:
    """The run registry of K27, a TSV file with the model, run number and level of every blind run."""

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
        """Add the model, run number and level of a blind run. Other arms come back unchanged.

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
        return dataclasses.replace(score, model=row["model"], run=int(row["run_number"]), level=level)
