"""Turn the files of two research helpers into a recording with a frame file."""

import base64
import bisect
import json
from abc import ABC, abstractmethod
from collections import defaultdict
from collections.abc import Hashable
from pathlib import Path
from typing import ClassVar, Self
from urllib.parse import unquote

from lesstests.hooks.frames import Frame, FrameFile, FrameKind
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import JavaTest, Outcome


class Trace:
    """The frames, test starts and outcomes read from the events of one helper run."""

    WORST_FIRST = (Outcome.FAILED, Outcome.ERROR, Outcome.SKIPPED, Outcome.PASSED)

    def __init__(self, source: Path) -> None:
        """Start empty. `source` names the events file in errors."""
        self.source = source
        self.frames: list[Frame] = []
        self.starts: list[tuple[int, str]] = []
        self.outcomes: dict[str, Outcome] = {}
        self._open: dict[Hashable, tuple[int, Frame]] = {}

    def start_test(self, ns: int, test: str) -> None:
        """Note that a test started, once per run of it."""
        self.starts.append((ns, test))
        self.outcomes.setdefault(test, Outcome.PASSED)

    def end_test(self, test: str, outcome: Outcome) -> None:
        """Keep the worst outcome over every run of a test."""
        known = self.outcomes.get(test, Outcome.PASSED)
        self.outcomes[test] = min(known, outcome, key=self.WORST_FIRST.index)

    def open(self, key: Hashable, line: int, frame: Frame) -> None:
        """Open a frame. Its end time gets set when it closes."""
        self._open[key] = (line, frame)

    def close(self, key: Hashable, line: int, ns: int) -> None:
        """Close a frame.

        Raises:
            ValueError: If the frame never opened or ends before it starts.
        """
        if key not in self._open:
            raise ValueError(f"{self.source}:{line}: an end without a start")
        opened, frame = self._open.pop(key)
        if ns < frame.start_ns:
            raise ValueError(f"{self.source}:{line}: the frame of line {opened} ends before it starts")
        self.frames.append(Frame(frame.kind, frame.hook, frame.test, frame.group, frame.start_ns, ns, frame.thread))

    def finish(self) -> Self:
        """Check that every frame closed.

        Returns:
            The trace.

        Raises:
            ValueError: If a frame never ended or the run holds no test.
        """
        if self._open:
            line = min(line for line, _ in self._open.values())
            raise ValueError(f"{self.source}:{line}: {len(self._open)} frames started and never ended")
        if not self.starts:
            raise ValueError(f"{self.source} holds no test")
        return self


class HelperRun(ABC):
    """The folder of one helper run: its lifecycle events and the timed exchanges its proxy saw."""

    name: ClassVar[str]

    def __init__(self, folder: Path) -> None:
        """Point at the run folder."""
        self.folder = folder

    @abstractmethod
    def trace(self) -> Trace:
        """Read the lifecycle events.

        Returns:
            The finished trace.
        """

    @abstractmethod
    def exchanges(self) -> list[Exchange]:
        """Read the timed exchanges that got an answer.

        Returns:
            The exchanges.
        """

    def write(self, out: Path) -> Recording:
        """Write a recording with `frames.jsonl`. Each exchange goes to the record of the test that started last.

        Returns:
            The recording.
        """
        trace, exchanges = self.trace(), self.exchanges()
        starts = sorted(trace.starts, key=lambda start: start[0])
        times = [ns for ns, _ in starts]
        owned: dict[str, list[Exchange]] = defaultdict(list)
        for exchange in exchanges:
            at = bisect.bisect_right(times, exchange.sent_ns or 0)
            owned[starts[max(at - 1, 0)][1]].append(exchange)
        recording = Recording(out)
        recording.write_meta({"imported_from": str(self.folder), "helper": self.name})
        for test in dict.fromkeys(test for _, test in starts):
            recording.save(RecordedTest(JavaTest.from_id(test), trace.outcomes[test], 0.0, owned[test]))
        FrameFile(out / "frames.jsonl").write(trace.frames)
        return recording


class JavaAgentRun(HelperRun):
    """A run of the JUnit agent: `hoist-events.tsv` and `proxy.jsonl`."""

    name = "java-agent"
    KINDS: ClassVar[dict[str, FrameKind]] = {
        "body": FrameKind.BODY,
        "beforeEach": FrameKind.BEFORE_TEST,
        "afterEach": FrameKind.AFTER_TEST,
        "beforeAll": FrameKind.SHARED,
        "afterAll": FrameKind.SHARED,
        "construct": FrameKind.SHARED,
    }
    OUTCOMES: ClassVar[dict[str, Outcome]] = {
        "SUCCESSFUL": Outcome.PASSED,
        "FAILED": Outcome.FAILED,
        "ABORTED": Outcome.SKIPPED,
    }

    def trace(self) -> Trace:
        """Pair start and end events. The agent logs a constructor before its test starts, so it counts as shared.

        Returns:
            The trace.
        """
        path = self.folder / "hoist-events.tsv"
        trace = Trace(path)
        classes: dict[str, list[str]] = defaultdict(list)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            ns, kind, phase, callback, current, thread, *detail = [*line.split("\t"), ""]
            test = "" if current == "-" else current.replace("#", ".")
            if kind == "class" and phase == "start":
                classes[thread].append(current)
            elif kind == "class" and classes[thread]:
                classes[thread].pop()
            elif kind == "test" and phase == "start":
                trace.start_test(int(ns), test)
            elif kind == "test":
                trace.end_test(test, self.OUTCOMES.get(detail[0], Outcome.ERROR))
            elif kind in self.KINDS and phase == "start":
                frame_kind = self.KINDS[kind]
                shared = frame_kind is FrameKind.SHARED
                group = (classes[thread] or [""])[-1] if shared else test.rsplit(".", 1)[0]
                hook = "" if frame_kind is FrameKind.BODY else callback
                frame = Frame(frame_kind, hook, "" if shared else test, group, int(ns), int(ns), thread)
                trace.open((kind, callback, current, thread), number, frame)
            elif kind in self.KINDS:
                trace.close((kind, callback, current, thread), number, int(ns))
        return trace.finish()

    def exchanges(self) -> list[Exchange]:
        """Read the proxy rows, leaving out requests that got no answer.

        Returns:
            The exchanges.
        """
        rows = [json.loads(line) for line in (self.folder / "proxy.jsonl").read_text(encoding="utf-8").splitlines()]
        return [Exchange.from_dict({**row["exchange"], "sent_ns": row["ns"]}) for row in rows if "exchange" in row]


class PytestPluginRun(HelperRun):
    """A run of the pytest plugin: `events.jsonl` and `exchanges.jsonl`."""

    name = "pytest-plugin"
    OUTCOMES: ClassVar[dict[str, Outcome]] = {
        "passed": Outcome.PASSED,
        "failed": Outcome.FAILED,
        "skipped": Outcome.SKIPPED,
    }

    @staticmethod
    def _escape(text: str) -> str:
        """Hide `%`, `.` and `/` the way a URL does, so a test id splits at the right dot.

        Returns:
            The text.
        """
        return text.replace("%", "%25").replace(".", "%2E").replace("/", "%2F")

    @classmethod
    def test_id(cls, node: str) -> str:
        """Turn a pytest node id into a test id, like `t.test_a::T.test_b[0%2E5]` for `t/test_a.py::T::test_b[0.5]`.

        Returns:
            The test id, which `node_id` turns back.

        Raises:
            ValueError: If the node is not in a Python file.
        """
        path, *names = node.split("::")
        if not path.endswith(".py") or not names:
            raise ValueError(f"not a test in a Python file: {node}")
        module = ".".join(cls._escape(part) for part in path.removesuffix(".py").split("/"))
        *classes, method = [cls._escape(name) for name in names]
        return "::".join([module, *classes]) + "." + method

    @staticmethod
    def node_id(test: str) -> str:
        """Turn a test id back into its pytest node id.

        Returns:
            The node id.
        """
        head, method = test.rsplit(".", 1)
        module, *classes = head.split("::")
        path = "/".join(unquote(part) for part in module.split(".")) + ".py"
        return "::".join([path, *map(unquote, classes), unquote(method)])

    def trace(self) -> Trace:
        """Pair start and end events. A fixture that is not function scoped counts as shared.

        A setup the helper suppressed ran no fixture code, so it makes no frame.

        Returns:
            The trace.
        """
        path = self.folder / "events.jsonl"
        trace = Trace(path)
        last = ""
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            event = json.loads(line)
            test = self.test_id(event["test"]) if event.get("test") else ""
            if test and test != last:
                trace.start_test(event["ns"], test)
                last = test
            if event["event"] == "result":
                trace.end_test(test, self.OUTCOMES.get(event["outcome"], Outcome.ERROR))
            if event["event"] not in ("start", "end") or event.get("suppressed"):
                continue
            key = (event["phase"], event.get("key") or test)
            if event["event"] == "end":
                trace.close(key, number, event["ns"])
                continue
            if event["phase"] == "body":
                kind = FrameKind.BODY
            elif event.get("scope") != "function":
                kind = FrameKind.SHARED
            else:
                kind = FrameKind.BEFORE_TEST if event["phase"] == "setup" else FrameKind.AFTER_TEST
            owner = "" if kind is FrameKind.SHARED else test
            group = test.rsplit(".", 1)[0]
            trace.open(key, number, Frame(kind, event.get("key", ""), owner, group, event["ns"], event["ns"]))
        return trace.finish()

    def exchanges(self) -> list[Exchange]:
        """Read the proxy rows, leaving out requests that got no answer.

        Returns:
            The exchanges.
        """
        found = []
        for line in (self.folder / "exchanges.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if "status" not in row:
                continue
            request = HttpRequest(
                row["method"],
                row["target"],
                Headers.from_list(row["request_headers"]),
                Body(base64.b64decode(row["request_body_b64"])),
            )
            body = Body(base64.b64decode(row.get("response_body_b64", "")))
            response = HttpResponse(row["status"], "", Headers.from_list(row["response_headers"]), body)
            found.append(Exchange(request, response, row["arrival_ns"]))
        return found


HELPERS: dict[str, type[HelperRun]] = {helper.name: helper for helper in (JavaAgentRun, PytestPluginRun)}
