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
    """Reads a study file of one system. Relative paths in it start at the folder of the file.

    It names the limits, the old tests, the fault sets and the score folders, and optionally a registry, a selection
    and notes on models. A score entry may give the model and run the registry lacks, or why it is void.
    """

    READERS: dict[str, ScoreReader] = {"fastapi": FastApiScore(), "booker": BookerScore(), "fineract": FineractScore()}

    # By Ruling 2 of K27 a session audit answers two questions per run, each with a note.
    AUDITS = {"saw": "saw_note", "inside_kit": "inside_note"}

    REQUIRED = ("path", "format")

    # Only the Fineract scorer writes its score into the run folder itself. Only there does a folder without a score
    # mean a run that waits or a void attempt. Elsewhere the score sits in a folder of its own and must be there.
    RUN_FOLDERS = ("fineract",)

    TEXT = ("path", "format", "kind", "model", "void", "note", *AUDITS, *AUDITS.values())

    CHOICES = {"format": tuple(READERS), "kind": tuple(ArmKind), **dict.fromkeys(AUDITS, ("yes", "no"))}

    def __init__(self, path: Path) -> None:
        """Read the study file."""
        self._raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        self._folder = path.parent
        for entry in self._raw.get("scores", []):
            self._check(entry)

    @classmethod
    def _check(cls, entry: dict[str, Any]) -> None:
        """Check the fields a person writes into one score entry, before anything is built.

        Raises:
            ValueError: If `path` or `format` is missing, a field is unknown or null, a text field is blank, `run` is
                not a whole number above zero, a choice is not a known value, an audit note lacks its answer, or
                a void attempt has a format whose score is not in its run folder.
        """
        run = Path(str(entry.get("path", ""))).name
        if lost := [key for key in cls.REQUIRED if key not in entry]:
            raise ValueError(f"Score entry {run or entry}: needs the field {' and '.join(lost)}")
        for key, value in entry.items():
            if key == "run":
                problem = "" if type(value) is int and value > 0 else "must be a whole number above zero"
            elif key in cls.CHOICES:
                problem = "" if value in cls.CHOICES[key] else f"must be one of {', '.join(cls.CHOICES[key])}"
            elif key in cls.TEXT:
                problem = "" if isinstance(value, str) and value.strip() else "must be text with more than spaces"
            else:
                problem = "is not a field of a score entry"
            if problem:
                raise ValueError(f"Score entry {run}, field {key}: {problem}, not {value!r}")
        for answer, note in cls.AUDITS.items():
            if note in entry and answer not in entry:
                raise ValueError(f"Score entry {run}, field {note}: needs the answer {answer}")
        if "void" in entry and entry["format"] not in cls.RUN_FOLDERS:
            raise ValueError(f"Score entry {run}, field void: a void attempt is not supported for {entry['format']}")

    def _path(self, value: str) -> Path:
        return self._folder / value

    def _table(self, raw: dict[str, Any]) -> KillTable:
        """Read one fault set and cut it to the faults the design samples, if it names them.

        Returns:
            The kill table.

        Raises:
            ValueError: If the kill table format is unknown, `complete` is not a Boolean or the sample holds no list.
        """
        ref = FaultSetRef(raw["name"], Origin(raw["origin"]), raw["made_by"])
        path, kind, complete = self._path(raw["kills"]), raw.get("format", "rows"), raw.get("complete", True)
        if not isinstance(complete, bool):
            raise ValueError(f"Fault set {raw['name']}, field complete: must be true or false, not {complete!r}")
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
        """Read every score folder, label each run and score the selection.

        Returns:
            The scores in the order of the file, then the versions of the selection.

        Raises:
            ValueError: If a format is of another system, a path leads to a folder of another name, two entries point
                at one folder, or a run is not who the registry says it is. Also when a blind run has no model in a
                labelled study, or two runs share a run.
        """
        registry = Registry.load(self._path(self._raw["registry"])) if "registry" in self._raw else None
        faults = {table.ref.name: frozenset(table.killers) for table in tables.tables}
        entries = self._raw.get("scores", [])

        # A study without a registry and without models shows its runs unlabelled, as before models were checked.
        labelled = registry is not None or any("model" in entry for entry in entries)
        found, folders = [], {}
        for entry in entries:
            if entry["format"] != self._raw["system"]:
                raise ValueError(f"{entry['path']} is a {entry['format']} score, the study is of {self._raw['system']}")
            folder = self._path(entry["path"])
            if (resolved := folder.resolve()).name != folder.name:
                raise ValueError(f"Score entry {entry['path']} leads to {resolved.name}, so it needs that name")
            if resolved in folders:
                raise ValueError(f"Score entries {folders[resolved]} and {entry['path']} point at the same folder")
            folders[resolved] = entry["path"]
            score = self._who(entry, folder, registry, faults)
            if labelled and score.kind is ArmKind.BLIND and not (score.model or "").strip():
                raise ValueError(f"{score.name} has no model in the registry or the study")
            if note := entry.get("note"):
                score = dataclasses.replace(score, note=", ".join(filter(None, (score.note, note))))
            audits = {
                key: AuditAnswer.parse(entry[key], entry.get(note)) for key, note in self.AUDITS.items() if key in entry
            }
            found.append(dataclasses.replace(score, **audits))
        self._distinct(found)
        if "selection" in self._raw:
            found += tables.score_selection(self._path(self._raw["selection"]))
        return found

    def _who(
        self, entry: dict[str, Any], folder: Path, registry: Registry | None, faults: dict[str, frozenset[str]]
    ) -> ArmScore:
        """Read one score folder and label it. A registry row is the one source of who a run is.

        Returns:
            The score with its model, run and level. The entry gives them only when the registry has no row.

        Raises:
            ValueError: If the entry differs from its registry row, a registered folder or a needed score is missing,
                or a scored blind run is not in the registry.
        """
        reader = self.READERS[entry["format"]]
        if registered := registry.find(folder.name, self._raw["system"]) if registry else None:
            registered.check(entry)
            if not folder.is_dir():
                raise ValueError(f"Score entry {folder.name}: the registry has the run, but {folder} is missing")
        if entry["format"] not in self.RUN_FOLDERS and not (folder / reader.PUBLISHED).is_file():
            raise ValueError(f"Score entry {folder.name}: {folder / reader.PUBLISHED} is missing")
        kind = ArmKind(entry.get("kind", ArmKind.BLIND.value))
        score = self._void(entry, reader, kind) if "void" in entry else reader.read(folder, kind, faults)
        if registered:
            return registered.label(score)
        if registry and kind is ArmKind.BLIND and not (score.waiting or score.void):
            raise ValueError(f"{score.name} is not in the registry")
        return dataclasses.replace(score, **{key: entry[key] for key in ("model", "run") if key in entry})

    @staticmethod
    def _distinct(scores: list[ArmScore]) -> None:
        """Check the labelled blind runs, so one model is one string and one run number is one run.

        Raises:
            ValueError: If a model has spaces around it, or two blind runs that are not void share model and run.
        """
        seen: dict[tuple[str, int], str] = {}
        for score in scores:
            if score.kind is not ArmKind.BLIND or not score.model:
                continue
            if score.model != score.model.strip():
                raise ValueError(f"{score.name}: the model {score.model!r} has spaces around it")
            if score.void or score.run is None:
                continue
            if (first := seen.setdefault((score.model, score.run), score.name)) != score.name:
                raise ValueError(f"{first} and {score.name} are both run {score.run} of {score.model}")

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
        return ArmScore(folder.name, kind, SuiteSize(None), {}, void=entry["void"])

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
