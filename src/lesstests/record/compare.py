"""Compare saved observations using two full runs to identify unstable body fields."""

import json
import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree


class LiveComparison:
    """Compare exact membership, ordered exchanges, response fields and failure locations."""

    @staticmethod
    def names(pick: Path) -> set[str]:
        """Read a pick with one distinct identifier per line.

        Returns:
            The selected identifiers.

        Raises:
            ValueError: If the pick is empty or contains blank or duplicate identifiers.
        """
        lines = pick.read_text().splitlines()
        if not lines or any(not name.strip() for name in lines) or len(set(lines)) != len(lines):
            raise ValueError(f"Invalid pick in {pick}")
        return set(lines)

    @classmethod
    def fields(cls, value: Any, path: tuple = ()) -> dict:
        """Represent JSON shape and typed scalar values at exact paths.

        Returns:
            A field map that also distinguishes empty arrays and objects.
        """
        result = {path: (type(value).__name__, None)}
        if isinstance(value, dict):
            children = value.items()
        elif isinstance(value, list):
            children = enumerate(value)
        else:
            return {path: (type(value).__name__, value)}
        for key, child in children:
            result.update(cls.fields(child, (*path, key)))
        return result

    @classmethod
    def body(cls, stored: dict) -> dict:
        """Read a JSON body structurally or retain its literal representation.

        Returns:
            The field map for one response.
        """
        if "text" in stored:
            try:
                return cls.fields(json.loads(stored["text"]))
            except ValueError:
                pass
        return {(): ("literal", stored)}

    @staticmethod
    def failure(folder: Path, name: str) -> tuple | None:
        """Find the exception class and first source frame of the test in its report.

        Returns:
            The location, or None when no frame was recorded.
        """
        report = folder / "testng" / name
        owner, method = name.rsplit(".", 1)
        traces = []
        for path in sorted((report / "junitreports").glob("*.xml")):
            for case in ElementTree.parse(path).iter("testcase"):
                if (case.get("classname"), case.get("name")) == (owner, method):
                    for tag in ("error", "failure"):
                        for node in case.findall(tag):
                            traces.append((node.get("type"), node.get("message"), node.text or ""))
        if not traces and (report / "console.log").exists():
            log = (report / "console.log").read_text(errors="replace")
            exceptions = re.finditer(r"(?m)^([\w.$]+(?:Error|Exception))(?::|$)", log)
            for match in exceptions:
                trace = log[match.end() :]
                message = re.split(r"(?m)^\s*at [\w.$/]+\(", trace, maxsplit=1)[0].strip()
                traces.append((match[1], message, trace))
        for exception, message, trace in traces:
            frame = re.search(r"(?m)^\s*at (" + re.escape(owner) + r"\.[\w$<>]+\([^()]+:\d+\))", trace)
            if exception and frame and message:
                return exception, message, frame[1]
        return None

    @classmethod
    def read(cls, folder: Path, name: str) -> tuple:
        """Load the fields used for one test.

        Returns:
            Outcome, ordered signatures, bodies and failure site.

        Raises:
            ValueError: If the identifier in the record differs from its name.
        """
        row = json.loads((folder / "tests" / (name + ".json")).read_text())
        if row["test"] != name:
            raise ValueError(f"Identifier differs in {folder}: {name}")
        exchanges = row["exchanges"]
        signature = [(e["request"]["method"], e["request"]["target"], e["response"]["status"]) for e in exchanges]
        site = cls.failure(folder, name) if row["outcome"] in {"failed", "error"} else ()
        return row["outcome"], signature, [cls.body(e["response"]["body"]) for e in exchanges], site

    @staticmethod
    def same_site(a: tuple | None, b: tuple | None, ref: tuple | None, live: tuple | None) -> bool | None:
        """Compare failure identities while allowing numeric tokens that vary in aligned controls.

        Returns:
            Agreement, or None if either observation lacks a failure location.
        """
        if ref is None or live is None or ref == live:
            return None if ref is None or live is None else True
        if not (a and b and ref and live):
            return False
        if len({(site[0], site[2]) for site in (a, b, ref, live)}) != 1:
            return False
        parts = [re.split(r"(?<![\w.])([+-]?\d+(?:\.\d+)?)(?![\w.])", site[1]) for site in (a, b, ref, live)]
        if len({len(tokens) for tokens in parts}) != 1:
            return False
        return all(
            base == current
            or (index % 2 == 1 and first != second and parts[0][::2] == parts[1][::2] == parts[2][::2] == parts[3][::2])
            for index, (first, second, base, current) in enumerate(zip(*parts, strict=True))
        )

    @classmethod
    def compare(cls, first: Path, second: Path, arm: Path, pick: set[str], archive: Path) -> list:
        """Compare every selected test to both controls and the archive.

        Returns:
            One detailed result per selected test.

        Raises:
            ValueError: If the arm has extra or missing tests.
        """
        if {p.stem for p in (arm / "tests").glob("*.json")} != pick:
            raise ValueError(f"Recorded test identifiers differ from the pick in {arm}")
        results = []
        for name in sorted(pick):
            a, b, live, old = (cls.read(folder, name) for folder in (first, second, arm, archive))
            masks = set()
            if a[1] == b[1] == live[1]:
                for i, (left, right) in enumerate(zip(a[2], b[2], strict=True)):
                    for key in left.keys() & right.keys():
                        kind, value = left[key]
                        if kind == right[key][0] and kind not in {"dict", "list", "literal"} and value != right[key][1]:
                            masks.add((i, key))
            checks = {}
            for label, ref in (("first", a), ("second", b), ("archive", old)):
                body = len(ref[2]) == len(live[2]) and all(
                    left.keys() == right.keys()
                    and all(
                        left[k] == right[k] or ((i, k) in masks and ref[1] == live[1] and left[k][0] == right[k][0])
                        for k in left
                    )
                    for i, (left, right) in enumerate(zip(ref[2], live[2], strict=False))
                )
                site = cls.same_site(a[3], b[3], ref[3], live[3])
                checks[label] = dict(outcome=ref[0] == live[0], sequence=ref[1] == live[1], body=body, site=site)
            results.append(dict(test=name, unstable=a != b, mask_count=len(masks), checks=checks, outcome=live[0]))
        return results
