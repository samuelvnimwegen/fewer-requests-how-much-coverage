"""A study file that names the kill tables and the outside scores of one system, and builds its table from them."""

import dataclasses
import json
from pathlib import Path
from typing import Any

from lesstests.arms.handin import FaultSetRef, Origin, SizeLimits, SuiteSize
from lesstests.arms.outside import BookerScore, FastApiScore, FineractScore, Registry, ScoreReader
from lesstests.arms.reading import ReadingRule, SystemRules
from lesstests.arms.scoring import ArmKind, ArmScore, AuditAnswer, KillTable, KillTables
from lesstests.arms.table import ArmTable


class ArmStudy:
    """Reads a study file. Relative paths in it start at the folder of the file.

    The file names the system, its limits, the pool of old tests, the fault sets with their kill tables, the score
    folders with their format, kind and note, and optionally the run registry, a `selection.json` and notes on models.
    A score entry may give the `model` and `run` of a run the registry lacks, or why its attempt is `void`.
    """

    READERS: dict[str, ScoreReader] = {"fastapi": FastApiScore(), "booker": BookerScore(), "fineract": FineractScore()}

    # By Ruling 2 of K27 a session audit answers two questions per run, each with a note.
    AUDITS = {"saw": "saw_note", "inside_kit": "inside_note"}

    def __init__(self, path: Path) -> None:
        """Read the study file."""
        self._raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        self._folder = path.parent

    def _path(self, value: str) -> Path:
        return self._folder / value

    def _table(self, raw: dict[str, Any]) -> KillTable:
        """Read one fault set and cut it to the faults the design samples, if it names them.

        Returns:
            The kill table.

        Raises:
            ValueError: If the kill table format is unknown, or the sample file holds no list.
        """
        ref = FaultSetRef(raw["name"], Origin(raw["origin"]), raw["made_by"])
        path, kind, complete = self._path(raw["kills"]), raw.get("format", "rows"), raw.get("complete", True)
        if (read := {"rows": KillTable.from_rows, "csv": KillTable.from_csv}.get(kind)) is None:
            raise ValueError(f"Unknown kill table format {kind}. Known: rows, csv")
        table = read(path, ref, complete)
        if "only" not in raw:
            return table
        text = self._path(raw["only"]).read_text(encoding="utf-8")
        ids = json.loads(text) if raw["only"].endswith(".json") else text.split()

        # A sample file of the kits is a list, or an object that keeps the list under `sample` or `caught`.
        if isinstance(ids, dict):
            ids = ids["sample"] if "sample" in ids else ids.get("caught")
        if not isinstance(ids, list):
            raise ValueError(f"{raw['only']} holds no list of fault ids")
        return table.only(ids)

    def scores(self, tables: KillTables) -> list[ArmScore]:
        """Read every score folder, label the blind runs from the registry and score the selection.

        Returns:
            The scores in the order of the file, then the versions of the selection.

        Raises:
            ValueError: If a format is unknown or of another system, an audit answer is not yes or no, or a blind run
                has no model.
        """
        registry = Registry.load(self._path(self._raw["registry"])) if "registry" in self._raw else None
        faults = {table.ref.name: frozenset(table.killers) for table in tables.tables}
        found = []
        for entry in self._raw.get("scores", []):
            if (reader := self.READERS.get(entry["format"])) is None:
                raise ValueError(f"Unknown score format {entry['format']}. Known: {', '.join(self.READERS)}")
            if entry["format"] != self._raw["system"]:
                raise ValueError(f"{entry['path']} is a {entry['format']} score, the study is of {self._raw['system']}")
            folder, kind = self._path(entry["path"]), ArmKind(entry.get("kind", ArmKind.BLIND.value))
            score = self._void(entry, reader, kind) if "void" in entry else reader.read(folder, kind, faults)
            score = self._named(entry, registry.label(score) if registry else score)
            if note := entry.get("note"):
                score = dataclasses.replace(score, note=", ".join(filter(None, (score.note, note))))
            audits = {
                key: AuditAnswer.parse(entry[key], entry.get(note)) for key, note in self.AUDITS.items() if key in entry
            }
            score = dataclasses.replace(score, **audits)
            found.append(score)
        if "selection" in self._raw:
            found += tables.score_selection(self._path(self._raw["selection"]))
        return found

    def _void(self, entry: dict[str, Any], reader: ScoreReader, kind: ArmKind) -> ArmScore:
        """Make the row of a void attempt, which has no score and never counts.

        Returns:
            The score with its reason and nothing measured.

        Raises:
            ValueError: If the run has a published score, so a scored run cannot be hidden this way.
        """
        folder = self._path(entry["path"])
        if (folder / reader.PUBLISHED).is_file():
            raise ValueError(f"{folder.name} is void in the study but has a published score {reader.PUBLISHED}")
        return ArmScore(folder.name, kind, SuiteSize(None), {}, void=str(entry["void"]))

    @staticmethod
    def _named(entry: dict[str, Any], score: ArmScore) -> ArmScore:
        """Take the model and run number a score entry gives. The registry wins and must agree.

        Returns:
            The labelled score.

        Raises:
            ValueError: If the entry and the registry differ, or a blind run has a model from neither.
        """
        named = {key: entry[key] for key in ("model", "run") if key in entry}
        if differ := [key for key, value in named.items() if getattr(score, key) not in (None, value)]:
            raise ValueError(f"{score.name}: the study and the registry give another {' and '.join(differ)}")
        score = dataclasses.replace(score, **named)
        if score.kind is ArmKind.BLIND and score.model is None:
            raise ValueError(f"{score.name} has no registry row and no model in the study")
        return score

    def table(self) -> ArmTable:
        """Build the table of the system.

        Returns:
            The table, ready to write.

        Raises:
            ValueError: If a set marked made here is not one the design of the system names, or a note names no model.
        """
        system = self._raw["system"]
        rules = SystemRules.of(system, SizeLimits(**self._raw["limits"]) if "limits" in self._raw else None)
        tables = KillTables.of([self._table(raw) for raw in self._raw["fault_sets"]], self._raw.get("pool", ()))
        made = [t.ref.name for t in tables.tables if t.ref.origin == Origin.MADE_HERE]
        made = [name for name in made if name not in rules.required]
        if made:
            raise ValueError(
                f"The design of {system} names no fault set made here called {', '.join(made)}. "
                "Only the ruled sets decide, so mark it public to show it without deciding."
            )
        return ArmTable(system, ReadingRule(rules, tables), self.scores(tables), self._raw.get("model_notes", {}))
