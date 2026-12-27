"""Route shapes learned from recorded traffic, for a suite with no API description."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Self
from urllib.parse import unquote

from lesstests.coverage.traffic_values import Traffic
from lesstests.suite.layout import Call, SuiteSource

GROUPED = ("{id}", "{uuid}", "{tok}")
VERSION = re.compile(r"v[0-9]+(?:\.[0-9]+)*(?:(?:alpha|beta)[0-9]*)?", re.IGNORECASE)


@dataclass(slots=True)
class RouteShapes:
    """Which path segments name a thing, and which are fixed words of the API.

    A segment is a variable when one of three rules holds. `Traffic` groups it, as a number, a uuid or a long
    mixed token. Its text was sent or answered as a string value somewhere in the recording. Or it shares an
    inner child that is a word with a sibling, like `/collections/a/points/scroll` and `/collections/b/points/scroll`.
    A child that was a string value itself is no such word, like `DEFAULT` in `/jobs/DEFAULT/a`.
    Version markers and the words immediately before them stay fixed. A shared lookup route alone
    does not make the name of a collection that creates items variable.
    A seen value under three or more different raw parents is a word of the API, like `search`.
    """

    variable: set[tuple[tuple[str, ...], str]] = field(default_factory=set)

    services: dict[str, "RouteShapes"] = field(default_factory=dict)

    @staticmethod
    def _strings(value: Any, out: set[str]) -> None:
        """Collect the string values of a JSON value, not its keys."""
        stack = [value]
        while stack:
            value = stack.pop()
            if isinstance(value, dict):
                stack.extend(value.values())
            elif isinstance(value, list):
                stack.extend(value)
            elif isinstance(value, str) and len(value) >= 3:
                out.add(value)

    @staticmethod
    def _raw(call: Call) -> tuple[str, ...]:
        path = call.raw_path.removeprefix("/")
        return tuple(unquote(part, errors="surrogateescape") for part in path.split("/")) if path else ()

    @staticmethod
    def _group(part: str) -> str:
        if VERSION.fullmatch(part):
            return part
        literal = RouteShapes._literal(part)
        return Traffic.segments(literal)[0] if literal else ""

    @staticmethod
    def _literal(part: str) -> str:
        # Keep a slash in a value distinct from a path separator and a literal marker distinct from an id.
        text = part.replace("%", "%25").replace("/", "%2F").replace("{", "%7B").replace("}", "%7D")
        return "".join(f"%{ord(c) - 0xDC00:02X}" if 0xDC80 <= ord(c) <= 0xDCFF else c for c in text)

    @classmethod
    def _segments(cls, call: Call) -> tuple[str, ...]:
        return tuple(cls._group(part) for part in cls._raw(call))

    @classmethod
    def learn(cls, calls: list[Call] | SuiteSource) -> Self:
        """Learn the variables from the root down, so a variable found at one depth shapes the parents below it.

        Returns:
            The shapes.
        """
        # Only a path segment can become a name. Other JSON strings can be large and unique to each answer.
        paths: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        created: dict[str, set[tuple[str, ...]]] = defaultdict(set)
        for call in calls:
            path = cls._segments(call)
            paths[call.service].add(path)
            if call.method == "POST" and call.status == 201:
                created[call.service].add(path)
        segments = {name: {part for path in group for part in path} for name, group in paths.items()}
        seen: dict[str, set[str]] = defaultdict(set)
        for call in calls:
            values = {value for _, value in call.query if len(value) >= 3}
            cls._strings(call.request_json, values)
            cls._strings(call.answer_json, values)
            seen[call.service].update(segments[call.service].intersection(cls._literal(value) for value in values))
        shapes = cls._learn(paths.pop("", set()), created[""], seen[""])
        shapes.services = {name: cls._learn(group, created[name], seen[name]) for name, group in paths.items()}
        return shapes

    @classmethod
    def _learn(cls, paths: set[tuple[str, ...]], created: set[tuple[str, ...]], seen: set[str]) -> Self:
        collections = {path[:-1] for path in paths if path and path[-1] in GROUPED and path[:-1] in created}
        shapes = cls()
        for depth in range(max((len(path) for path in paths), default=0)):
            children: dict[tuple[str, ...], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
            fixed: set[tuple[tuple[str, ...], str]] = set()
            creating: set[tuple[tuple[str, ...], str]] = set()
            raw_parents: dict[tuple[tuple[str, ...], str], set[tuple[str, ...]]] = defaultdict(set)
            for path in paths:
                if len(path) > depth:
                    parent = tuple(shapes.shaped(path[:depth]))
                    part = path[depth]
                    raw_parents[parent, part].add(path[:depth])
                    if VERSION.fullmatch(part) or (len(path) > depth + 1 and VERSION.fullmatch(path[depth + 1])):
                        fixed.add((parent, part))

                    if len(path) == depth + 1 and path in collections:
                        creating.add((parent, part))

                    # Only an inner child counts, one with children of its own. A shared leaf proves nothing,
                    # and neither does a grouped child: `/pets/1/tags` and `/owners/2/pets` share only `{id}`.
                    below = path[depth + 1 : depth + 2] if len(path) > depth + 2 else ()
                    children[parent][path[depth]].update(part for part in below if part and part not in GROUPED)
            for parent, kids in children.items():
                # Each set contributes at most once per sibling, even if several paths share that child.
                counts = Counter(child for below in kids.values() for child in below)
                for kid, below in kids.items():
                    private = sum(counts[child] == 1 for child in below)
                    shared = len(below) - private
                    # A child that was a value itself is a name, so it says nothing about its parent.
                    proof = any(counts[child] > 1 and child not in seen for child in below)
                    if private >= 2 and private > shared:
                        continue
                    named = kid in seen and len(raw_parents[parent, kid]) < 3
                    shared_lookup = proof and (parent, kid) not in creating
                    if kid and kid not in GROUPED and (parent, kid) not in fixed and (named or shared_lookup):
                        shapes.variable.add((parent, kid))
        return shapes

    def shaped(self, segments: tuple[str, ...] | list[str]) -> list[str]:
        """Put `{name}` in place of every learned variable.

        Returns:
            The shaped segments.
        """
        out: list[str] = []
        for part in segments:
            out.append("{name}" if (tuple(out), part) in self.variable else part)
        return out

    def operation(self, call: Call) -> str:
        """Name the operation of a request.

        Returns:
            The method and route shape, like `GET /indexes/{name}/documents/{id}`.
        """
        shapes = self.services.get(call.service, self)
        prefix = call.service + ":" if call.service else ""
        return f"{call.method} {prefix}/{'/'.join(shapes.shaped(self._segments(call)))}"
