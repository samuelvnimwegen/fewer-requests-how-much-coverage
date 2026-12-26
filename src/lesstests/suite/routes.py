"""Route shapes learned from recorded traffic, for a suite with no API description."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Self

from lesstests.coverage.traffic_values import Traffic
from lesstests.suite.layout import Call

GROUPED = ("{id}", "{uuid}", "{tok}")


@dataclass(slots=True)
class RouteShapes:
    """Which path segments name a thing, and which are fixed words of the API.

    A segment is a variable when one of three rules holds. `Traffic` groups it, as a number, a uuid or a long
    mixed token. Its text was sent or answered as a string value somewhere in the recording. Or it shares an
    inner child that is a word with a sibling, like `/collections/a/points/scroll` and `/collections/b/points/scroll`.
    A seen value under three or more different raw parents is a word of the API, like `search`.
    """

    variable: set[tuple[str, str]] = field(default_factory=set)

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

    @classmethod
    def learn(cls, calls: list[Call]) -> Self:
        """Learn the variables from the root down, so a variable found at one depth shapes the parents below it.

        Returns:
            The shapes.
        """
        groups: dict[str, list[Call]] = defaultdict(list)
        for call in calls:
            groups[call.service].append(call)
        shapes = cls._learn(groups.pop("", []))
        shapes.services = {name: cls._learn(group) for name, group in groups.items()}
        return shapes

    @classmethod
    def _learn(cls, calls: list[Call]) -> Self:
        seen: set[str] = set()
        for call in calls:
            cls._strings(call.request_json, seen)
            cls._strings(call.answer_json, seen)
            seen.update(value for _, value in call.query if len(value) >= 3)
        paths = sorted({tuple(Traffic.segments(call.path)) for call in calls})
        shapes = cls()
        for depth in range(max((len(path) for path in paths), default=0)):
            children: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
            raw_parents: dict[tuple[str, str], set[tuple[str, ...]]] = defaultdict(set)
            for path in paths:
                if len(path) > depth:
                    parent = "/".join(shapes.shaped(path[:depth]))
                    raw_parents[parent, path[depth]].add(path[:depth])

                    # Only an inner child counts, one with children of its own. A shared leaf proves nothing,
                    # and neither does a grouped child: `/pets/1/tags` and `/owners/2/pets` share only `{id}`.
                    below = path[depth + 1 : depth + 2] if len(path) > depth + 2 else ()
                    children[parent][path[depth]].update(part for part in below if part not in GROUPED)
            for parent, kids in children.items():
                # Each set contributes at most once per sibling, even if several paths share that child.
                counts = Counter(child for below in kids.values() for child in below)
                for kid, below in kids.items():
                    shared = any(counts[child] > 1 for child in below)
                    named = kid in seen and len(raw_parents[parent, kid]) < 3
                    if kid not in GROUPED and (named or shared):
                        shapes.variable.add((parent, kid))
        return shapes

    def shaped(self, segments: tuple[str, ...] | list[str]) -> list[str]:
        """Put `{name}` in place of every learned variable.

        Returns:
            The shaped segments.
        """
        out: list[str] = []
        for part in segments:
            out.append("{name}" if ("/".join(out), part) in self.variable else part)
        return out

    def operation(self, call: Call) -> str:
        """Name the operation of a request.

        Returns:
            The method and route shape, like `GET /indexes/{name}/documents/{id}`.
        """
        shapes = self.services.get(call.service, self)
        prefix = call.service + ":" if call.service else ""
        return f"{call.method} {prefix}/{'/'.join(shapes.shaped(Traffic.segments(call.path)))}"
