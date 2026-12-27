"""Where the requests of a recording come from: test bodies, hooks around tests, shared fixtures or none."""

import bisect
import heapq
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any, Self

from lesstests.api_traffic.request_response import Exchange
from lesstests.request_breakdown.execution_intervals import ExecutionInterval, ExecutionPhase

OUTSIDE = "outside"
PLACES = (*(kind.value for kind in ExecutionPhase), OUTSIDE)


@dataclass(frozen=True, slots=True)
class PlacedExchange:
    """One exchange with the innermost frame open when the proxy got it."""

    exchange: Exchange
    frame: ExecutionInterval | None
    near_edge: bool

    @property
    def place(self) -> str:
        """The kind of its frame, or `outside` when no frame was open."""
        return self.frame.kind.value if self.frame else OUTSIDE


@dataclass(slots=True)
class HookUse:
    """One hook of one test class or module, with how often it ran and the requests it sent."""

    kind: ExecutionPhase
    group: str
    hook: str
    calls: int = 0
    requests: int = 0

    @property
    def candidate(self) -> bool:
        """Whether it runs around every test and sent at least one request."""
        return self.kind.around_test and self.requests > 0

    def to_dict(self) -> dict[str, Any]:
        """Turn the use into JSON friendly data.

        Returns:
            The use as a dict.
        """
        return asdict(self) | {"kind": self.kind.value}


class RequestBreakdown:
    """The exchanges of a recording joined with its frames by time.

    A proxy has no thread or test id, so the join trusts the clock alone. A request within `margin_ns` of a
    frame edge counts as near an edge, since a late log line or a request that crosses the edge can land wrong.
    """

    def __init__(self, placed: list[PlacedExchange], frames: list[ExecutionInterval], margin_ns: int) -> None:
        """Keep the joined exchanges and the frames."""
        self.placed = placed
        self.frames = frames
        self.margin_ns = margin_ns

    @classmethod
    def join(cls, frames: list[ExecutionInterval], exchanges: list[Exchange], margin_ns: int = 5_000_000) -> Self:
        """Give each exchange to the innermost frame open at its time. A frame holds its start but not its end.

        Returns:
            The split.

        Raises:
            ValueError: If an exchange has no time.
        """
        untimed = sum(exchange.sent_ns is None for exchange in exchanges)
        if untimed:
            raise ValueError(f"{untimed} exchanges have no time, so record the suite again with this version")
        ordered = sorted(frames, key=lambda frame: frame.start_ns)
        edges = sorted(edge for frame in frames for edge in (frame.start_ns, frame.end_ns))
        open_frames: list[tuple[tuple[int, int, int, str, str, str, str], int, ExecutionInterval]] = []
        started = 0
        placed = []
        for exchange in sorted(exchanges, key=lambda exchange: exchange.sent_ns or 0):
            at = exchange.sent_ns or 0
            while started < len(ordered) and ordered[started].start_ns <= at:
                heapq.heappush(open_frames, (cls._rank(ordered[started]), started, ordered[started]))
                started += 1

            # Time only moves on, so a frame that ended is gone for good once it reaches the top.
            while open_frames and open_frames[0][2].end_ns <= at:
                heapq.heappop(open_frames)
            frame = open_frames[0][2] if open_frames else None
            nearest = bisect.bisect_left(edges, at - margin_ns)
            near = nearest < len(edges) and edges[nearest] <= at + margin_ns
            placed.append(PlacedExchange(exchange, frame, near))
        return cls(placed, frames, margin_ns)

    @staticmethod
    def _rank(frame: ExecutionInterval) -> tuple[int, int, int, str, str, str, str]:
        """Order frames so the innermost one comes first: the latest start, then the earliest end.

        An exact tie falls to the kind in the order of `ExecutionPhase`, then to the names, never to the file order.

        Returns:
            The sort key.
        """
        kind = list(ExecutionPhase).index(frame.kind)
        return (-frame.start_ns, frame.end_ns, kind, frame.hook, frame.test, frame.group, frame.thread)

    @property
    def requests(self) -> int:
        """All requests of the recording."""
        return len(self.placed)

    @property
    def near_edge(self) -> int:
        """The requests that sit close to a frame edge, whose place may be wrong."""
        return sum(placed.near_edge for placed in self.placed)

    def by_place(self) -> dict[str, int]:
        """Count the requests per place.

        Returns:
            Every place with its requests, zero included.
        """
        counts = Counter(placed.place for placed in self.placed)
        return {place: counts[place] for place in PLACES}

    @property
    def hook_share(self) -> float:
        """The part of all requests that hooks around a test sent, 0 when there are none."""
        places = self.by_place()
        around = places[ExecutionPhase.BEFORE_TEST.value] + places[ExecutionPhase.AFTER_TEST.value]
        return around / self.requests if self.requests else 0.0

    def hooks(self) -> list[HookUse]:
        """Count calls and requests per hook of each class or module.

        Returns:
            The uses, the most requests first.
        """
        uses: dict[tuple[ExecutionPhase, str, str], HookUse] = {}
        for frame in self.frames:
            if frame.kind is not ExecutionPhase.BODY:
                key = (frame.kind, frame.group, frame.hook)
                uses.setdefault(key, HookUse(*key)).calls += 1
        for placed in self.placed:
            frame = placed.frame
            if frame is not None and frame.kind is not ExecutionPhase.BODY:
                uses[frame.kind, frame.group, frame.hook].requests += 1
        return sorted(uses.values(), key=lambda use: (-use.requests, use.group, use.hook, use.kind.value))

    def to_dict(self) -> dict[str, Any]:
        """Turn the split into JSON for scripts.

        Returns:
            The counts, every hook and the candidates.
        """
        hooks = self.hooks()
        return {
            "requests": self.requests,
            "near_edge": self.near_edge,
            "margin_ms": self.margin_ns / 1e6,
            "places": self.by_place(),
            "hook_share": self.hook_share,
            "hooks": [use.to_dict() for use in hooks],
            "candidates": [use.to_dict() for use in hooks if use.candidate],
        }

    def report(self) -> str:
        """Write the split as text for people.

        Returns:
            The report.
        """
        total = self.requests or 1
        lines = [f"{self.requests} requests, {self.near_edge} within {self.margin_ns / 1e6:g} ms of a frame edge", ""]
        lines += [f"{count:8} {count / total:7.1%}  {place}" for place, count in self.by_place().items()]
        lines += ["", f"Hooks around a test sent {self.hook_share:.1%} of all requests.", ""]
        lines.append(f"{'calls':>8} {'requests':>8}  {'kind':<11}  group  hook")
        for use in self.hooks():
            mark = "  candidate" if use.candidate else ""
            lines.append(f"{use.calls:8} {use.requests:8}  {use.kind.value:<11}  {use.group}  {use.hook}{mark}")
        candidates = sum(use.candidate for use in self.hooks())
        lines += ["", f"Candidates, hooks around a test that sent at least one request: {candidates}"]
        return "\n".join(lines)
