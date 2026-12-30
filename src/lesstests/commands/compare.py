"""The `compare` command."""

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lesstests.traffic.recording import Outcome, SuiteRecording

type Field = tuple[int | str, ...]


type Result = tuple[Outcome, list[tuple[str, str, int]], dict[Field, str]]


class CompareCommand:
    """Compares test outcomes and calls, with optional checks of JSON answers."""

    name = "compare"
    help = "Show which tests differ between two recordings"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the two recordings and optional body checks."""
        parser.add_argument("--base", type=Path, required=True)
        parser.add_argument("--other", type=Path, required=True)
        parser.add_argument("--bodies", action="store_true", help="Compare JSON answers too")
        parser.add_argument("--noise", type=Path, help="Repeat of the base run that reveals changing fields")

    def run(self, args: argparse.Namespace) -> int:
        """List every test that differs or only ran once.

        Returns:
            One when the recordings differ, otherwise zero.
        """
        base, other = (self._read(folder, args.bodies) for folder in (args.base, args.other))
        noise = self._read(args.noise, True) if args.noise and args.bodies else {}
        names = base.keys() | other.keys()
        changed = 0
        for name in sorted(names):
            before, calls, first = base.get(name, (None, [], {}))
            after, other_calls, second = other.get(name, (None, [], {}))
            if before != after:
                reason = f"{before or 'absent'} to {after or 'absent'}"
            elif calls != other_calls:
                reason = "requests or statuses differ"
            else:
                outcome, repeated_calls, repeat = noise.get(name, (before, calls, first))
                if outcome != before or repeated_calls != calls:
                    repeat = first
                keys = first.keys() | second.keys()
                if not any(first.get(k) != second.get(k) and first.get(k) == repeat.get(k) for k in keys):
                    continue
                reason = "JSON fields differ"
            print(f"{name}: {reason}")
            changed += 1
        print(f"{changed} of {len(names)} tests differ.")
        return int(bool(changed))

    def _read(self, folder: Path, bodies: bool) -> dict[str, Result]:
        """Read a recording in test order.

        Returns:
            Outcome, calls and optional fields by test.
        """
        results = {}
        for test in SuiteRecording.load(folder).tests:
            calls = [(e.request.method, urlsplit(e.request.target).path, e.response.status) for e in test.exchanges]
            fields = dict(self._fields([e.response.json for e in test.exchanges])) if bodies else {}
            results[test.name] = (test.outcome, calls, fields)
        return results

    def _fields(self, value: Any, path: Field = ()) -> Iterator[tuple[Field, str]]:
        """Index leaves by answer number, field names and list positions.

        Yields:
            A field path and the JSON text of its value.
        """
        if isinstance(value, dict | list) and value:
            for key, child in value.items() if isinstance(value, dict) else enumerate(value):
                yield from self._fields(child, (*path, key))
        else:
            yield path, json.dumps(value)
