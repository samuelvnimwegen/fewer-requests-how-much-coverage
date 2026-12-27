"""Read reviewed plans without importing a runner or the coverage solver."""

import hashlib
import json
import re
import shlex
import time
from collections import Counter
from collections.abc import Iterable, Set
from pathlib import Path
from urllib.parse import unquote

from .jvm_files import JvmFiles
from .plugin.lesstests_marks import OpenedFiles, PytestSources
from .rotation import Rotation


class DailyPlan:
    """The recorded files and the kept tests responsible for each omission."""

    @staticmethod
    def encode(plan: dict[str, object]) -> str:
        """Prepare a daily plan for review.

        Returns:
            JSON with a checksum to detect accidental edits.
        """
        text = json.dumps(plan | {"checksum": ""}, indent=1, sort_keys=True)
        digest = hashlib.sha256(text.encode()).hexdigest()
        return text.replace('"checksum": ""', f'"checksum": "{digest}"', 1)

    def __init__(self, path: Path) -> None:
        """Check identifiers, source hashes and links before using the plan.

        Raises:
            ValueError: If the plan is malformed.
        """
        try:
            text = path.read_text(encoding="utf-8").strip()
            plan = json.loads(text)
            checksum = plan["checksum"]
            if (
                not isinstance(checksum, str)
                or checksum != hashlib.sha256(text.replace(checksum, "", 1).encode()).hexdigest()
            ):
                raise ValueError
            self.recorded: int = plan["recorded"]
            self.sources: dict[str, str | None] = plan["sources"]
            self.dropped: dict[str, list[str]] = plan["dropped"]
            self.opened: dict[str, str] = plan.get("opened", {})
            self.workdays: int | None = plan.get("rotate")
            if (
                type(plan["version"]) is not int
                # Older versions do not know the field and would leave out more. They refuse version 2.
                or plan["version"] != (2 if "rotate" in plan else 1)
                or ("rotate" in plan and (type(self.workdays) is not int or self.workdays < 2))
                or type(self.recorded) is not int
                or self.recorded < 0
                or not isinstance(self.sources, dict)
                or not self.sources
                or not isinstance(self.dropped, dict)
                or not isinstance(self.opened, dict)
                or any(not re.fullmatch("[a-f0-9]{64}", value) for value in self.opened.values())
                or any(value is not None and not re.fullmatch("[a-f0-9]{64}", value) for value in self.sources.values())
                or any(
                    not self.sources.get(test)
                    or not isinstance(owners, list)
                    or not owners
                    or any(owner in self.dropped or not self.sources.get(owner) for owner in owners)
                    for test, owners in self.dropped.items()
                )
            ):
                raise ValueError(f"Invalid daily plan {path}")
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"Invalid daily plan {path}. Make the plan again.") from error
        self.due: dict[str, list[str]] = {}

    def rotate(self) -> Rotation | None:
        """Take the tests whose turn it is from the omissions.

        Returns:
            The day of this run, or None if the plan does not rotate.
        """
        if self.workdays is None:
            return None
        rotation = Rotation(self.workdays)
        self.due = {test: self.dropped.pop(test) for test in list(self.dropped) if rotation.due(test)}
        return rotation

    def edited(self, root: Path) -> list[str]:
        """Compare what the recorded suite read as data.

        Returns:
            The files and folders that differ now.
        """
        if modules := JvmFiles.modules(self.opened, root):
            return sorted(set[str]().union(*(module.edited(self.opened) for module in modules)))
        if self._older:
            return [OpenedFiles.rule]
        return [name for name, digest in self.opened.items() if OpenedFiles.digest(root, name) != digest]

    @property
    def _older(self) -> bool:
        """Whether helpers.cjs wrote this plan before it could follow all files. Its run then leaves out nothing."""
        runners = ("jest#", "mocha#", "vitest#")
        return OpenedFiles.rule not in self.opened and any(test.startswith(runners) for test in self.sources)

    def misplaced(self, tests: list[str], root: Path) -> str:
        """Say why a pytest run shares no test with the plan. Its ids start at the root folder that pytest chose.

        Returns:
            One line, or an empty text if they share a test.
        """
        if not self.sources.keys().isdisjoint(tests):
            return ""
        count = len(self.sources)
        line = f"None of the {count} tests in the plan is in this run. Pytest uses {root} as its root folder"
        above, below = self._prefix(self.sources, set(tests)), self._prefix(tests, self.sources.keys())
        if below:
            root = root / below
        elif above and root.as_posix().endswith(f"/{above}"):
            root = root.parents[above.count("/")]
        else:
            return f"{line}."
        return f"{line}, but the plan fits {root}. Add {shlex.quote(f'--rootdir={root}')} to the command."

    @staticmethod
    def _prefix(tests: Iterable[str], others: Set[str]) -> str:
        """Find the folder that has to go from the front of the ids to turn them into the other ids.

        Returns:
            The folder that fits most ids, or an empty text.
        """
        found = Counter[str]()
        for test in tests:
            file, _, name = test.partition("::")
            parts = file.split("/")
            found.update(
                "/".join(parts[:i]) for i in range(1, len(parts)) if f"{'/'.join(parts[i:])}::{name}" in others
            )
        return found.most_common(1)[0][0] if found else ""

    @staticmethod
    def _file(test: str) -> Path:
        if "::" in test:
            return Path(test.partition("::")[0])
        runner, _, title = test.partition("#")
        if runner in {"jest", "mocha", "vitest"} and "/" in title:
            return Path(unquote(title.partition("/")[0]))
        if title:
            return Path(runner.replace(".", "/") + ".class")
        return Path(test)

    @classmethod
    def always(cls, sources: dict[str, str | None]) -> str:
        """Name the files that a plan cannot check for changes.

        Returns:
            One sentence, or an empty text if every test has a hash.
        """
        files = Counter(str(cls._file(test)) for test, digest in sources.items() if not digest)
        if not files:
            return ""
        names = ", ".join(f"{name} ({count})" for name, count in files.most_common(3))
        more = f" and {len(files) - 3} more files" if len(files) > 3 else ""
        return (
            f"{files.total()} of {len(sources)} tests run every time, since their file cannot be checked for "
            f"changes: {names}{more}. Look there for a computed or missing import, or a repeated test id."
        )

    @staticmethod
    def brought_back(edited: list[str], tests: int, verb: str) -> str:
        """Say which opened Python file or folder costs a pytest plan its savings.

        Returns:
            What changed, who opened it and what to do.
        """
        first = f"The names of the Python files in {edited[0]}" if edited[0].endswith("/") else edited[0]
        others = f" and {len(edited) - 1} other{'s' * (len(edited) > 2)}" if len(edited) > 1 else ""
        return (
            f"{first}{others} changed. A test, a helper or the application opened {'them' if others else 'it'} while "
            f"the suite was recorded, so all {tests} tests {verb}. Record again after this change."
        )

    @staticmethod
    def often(opened: dict[str, str], root: Path) -> str:
        """Name the opened test files and application code, since their next edit brings back every test.

        Returns:
            One sentence, or an empty text if the suite only opened other files.
        """
        files = []
        for name in sorted(opened):
            path = Path(name)
            code = {"test", "tests"}.isdisjoint(path.parts) and (root / path.parent / "__init__.py").is_file()
            if path.match("test_*.py") or path.match("*_test.py") or (path.suffix == ".py" and code):
                files.append(name)
        if not files:
            return ""
        more = f" or {len(files) - 3} more file{'s' * (len(files) > 4)}" if len(files) > 3 else ""
        return (
            f"An edit of {', '.join(files[:3])}{more} brings back all tests, since the recorded suite opened "
            f"{'them' if len(files) > 1 else 'it'} as data. See docs/daily.md#limits."
        )

    @staticmethod
    def _digest(path: Path) -> str | None:
        try:
            if path.suffix == ".class":
                return JvmFiles.source(path)
            if not path.resolve().is_relative_to(Path.cwd()) or not path.is_file():
                return None
            with path.open("rb") as file:
                return hashlib.file_digest(file, "sha256").hexdigest()
        except (OSError, RuntimeError, ValueError):
            return None

    def stale(self, current: set[str] | None) -> bool:
        """Check the files without importing tests or starting a runner.

        Returns:
            True when no omissions remain or at least half have been lost.
        """
        tests = {self._file(test).absolute() for test in self.sources if "::" in test}
        inputs = PytestSources(Path.cwd(), tests) if tests else None
        edited, modules = self.edited(Path.cwd()), JvmFiles.modules(self.opened, Path.cwd())
        dirty = [module for module in modules if any(name.startswith(module.prefix) for name in edited)]
        files: dict[Path, str | None] = {}
        gone = set()
        missing = set()
        changed = set()
        unknown = set()
        for test, expected in self.sources.items():
            if current is not None and test not in current:
                gone.add(test)
                continue
            path, touched = self._file(test), bool(edited)
            # An edit in a module only brings back its own tests, as in the daily run.
            if homes := [module for module in modules if module.find(str(path))]:
                path, touched = homes[0].find(str(path)) or path, any(module in dirty for module in homes)
            if path not in files:
                files[path] = inputs.digest(path.absolute()) if inputs and "::" in test else self._digest(path)
            if files[path] is None:
                missing.add(test)
            elif expected is None:
                unknown.add(test)
            elif files[path] != expected or touched:
                changed.add(test)
        unavailable = gone | missing | changed | unknown
        lost = {test for test, owners in self.dropped.items() if not unavailable.isdisjoint([test, *owners])}
        restored = sum(test in changed or not changed.isdisjoint(self.dropped[test]) for test in lost - gone - missing)
        total = len(self.dropped)
        stale = len(lost) * 2 >= total
        age = max(0, int(time.time()) - self.recorded) // 86400
        removals = f"{len(gone)} gone, " if current is not None else ""
        hashes = f"{len(unknown)} without hashes, " if unknown else ""
        verdict = "Record again." if stale else "Keep the plan."
        if not total:
            verdict = "This plan never left out any tests. Run the full suite."
            if unavailable:
                verdict += " Record again if the suite changed."
        if tests and len(changed) == len(self.sources):
            verdict += " Older pytest plans also count all tests as changed."
        print(
            f"{age}d old, {len(self.sources)} recorded, {removals}{len(missing)} in missing files, "
            f"{hashes}{len(changed)} changed or possibly removed, {len(lost)} of {total} "
            f"({len(lost) / max(total, 1):.0%}) planned omissions lost, "
            f"{restored} ({restored / max(total, 1):.0%}) affected by edits. {verdict}"
        )
        if modules:
            for line in JvmFiles.reasons(edited, "would run"):
                print(line)
        elif self._older:
            print(
                "All tests would run, since this plan comes from an older lesstests and can miss changed files. "
                "Record again with LESSTESTS_SOURCES=1 and make a new plan."
            )
        elif edited and all(name.endswith((".py", "/")) for name in edited):
            print(self.brought_back(edited, len(self.sources), "would run"))
        elif edited:
            others = f" and {len(edited) - 1} other{'s' * (len(edited) > 2)}" if len(edited) > 1 else ""
            print(f"All tests would run, since {edited[0]}{others} changed or cannot be followed.")
        return stale
