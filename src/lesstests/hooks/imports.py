"""Turn the files of two research helpers into a recording with a frame file."""

import base64
import bisect
import hashlib
import json
import re
import shutil
from abc import ABC, abstractmethod
from collections import defaultdict
from collections.abc import Hashable
from dataclasses import replace
from pathlib import Path
from typing import ClassVar, Self
from urllib.parse import unquote

from lesstests.hooks.frames import Frame, FrameFile, FrameKind
from lesstests.hooks.split import HookSplit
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
        self._running: dict[str, list[tuple[int, str, list[bool]]]] = defaultdict(list)

    def start_test(self, ns: int, test: str, line: int, thread: str = "") -> None:
        """Note that a test started, once per run of it. A start of the running test is a child of it.

        Raises:
            ValueError: If another test is still running, since then the trace can't pair ends with starts.
        """
        other = next((name for name, runs in self._running.items() if runs and name != test), None)
        if other is not None:
            raise ValueError(
                f"{self.source}:{line}: {test} starts while {other} runs, and the import can't pair overlapping tests"
            )
        if self._running[test]:
            self._running[test][-1][2][0] = True
        self.starts.append((ns, test))
        self.outcomes.setdefault(test, Outcome.PASSED)
        self._running[test].append((line, thread, [False]))

    def end_test(self, test: str, outcome: Outcome, final: bool = True, thread: str = "") -> None:
        """Keep the worst outcome over every run of a test. A final outcome means the run finished.

        Raises:
            ValueError: If an end without a test id finds no container with children open on its thread.
        """
        if not test:
            # A JUnit container, such as a parameterized method, ends with no id after its children.
            runs = self._running.items()
            found = [(run[-1][0], name) for name, run in runs if run and run[-1][1] == thread and run[-1][2][0]]
            if not found:
                raise ValueError(f"{self.source}: an end without a test id finds no open container on thread {thread}")
            test = max(found)[1]
        known = self.outcomes.get(test, Outcome.PASSED)
        self.outcomes[test] = min(known, outcome, key=self.WORST_FIRST.index)
        # A JUnit factory and its children share one id, so every start needs its own end.
        if final and self._running[test]:
            self._running[test].pop()

    def open(self, key: Hashable, line: int, frame: Frame) -> None:
        """Open a frame. Its end time gets set when it closes.

        Raises:
            ValueError: If the same frame is open already.
        """
        if key in self._open:
            raise ValueError(f"{self.source}:{line}: the frame of line {self._open[key][0]} starts again")
        self._open[key] = (line, frame)

    def close(self, key: Hashable, line: int, ns: int, test: str | None = None) -> None:
        """Close a frame. A `test` other than the one the frame opened for means the trace can't tell the owner.

        Raises:
            ValueError: If the frame never opened, ends before it starts or changes its test.
        """
        if key not in self._open:
            raise ValueError(f"{self.source}:{line}: an end without a start")
        opened, frame = self._open.pop(key)
        if ns < frame.start_ns:
            raise ValueError(f"{self.source}:{line}: the frame of line {opened} ends before it starts")
        if test is not None and test != frame.test:
            raise ValueError(f"{self.source}:{line}: the trace can't tell the owner of the frame of line {opened}")
        self.frames.append(Frame(frame.kind, frame.hook, frame.test, frame.group, frame.start_ns, ns, frame.thread))

    def finish(self) -> Self:
        """Check that every frame closed.

        Returns:
            The trace.

        Raises:
            ValueError: If a frame never ended, a test never finished or the run holds no test.
        """
        if self._open:
            line = min(line for line, _ in self._open.values())
            raise ValueError(f"{self.source}:{line}: {len(self._open)} frames started and never ended")
        running = sorted(run[0] for runs in self._running.values() for run in runs)
        if running:
            raise ValueError(f"{self.source}:{running[0]}: {len(running)} test runs started and never finished")
        if not self.starts:
            raise ValueError(f"{self.source} holds no test")
        return self


class HelperRun(ABC):
    """The folder of one helper run: its lifecycle events and the timed exchanges its proxy saw."""

    name: ClassVar[str]
    FILES: ClassVar[tuple[str, str]]

    # A test id becomes a file name, and most file systems stop at 255 bytes.
    LONGEST_ID = 200

    def __init__(self, folder: Path, stopped_early: bool = False) -> None:
        """Point at the run folder. With `stopped_early`, tests that never ran are no reason to refuse the run."""
        self.folder = folder
        self.stopped_early = stopped_early

    @staticmethod
    def whole(value: object, path: Path, line: int, name: str = "ns") -> int:
        """Check that a time is a whole number.

        Returns:
            The time.

        Raises:
            ValueError: If it is not, naming the file and line.
        """
        if type(value) is not int:
            raise ValueError(f"{path}:{line}: {name} is not a whole number: {value!r}")
        return value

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

    @classmethod
    def safe_id(cls, test: str) -> str:
        """Cut a long test id and add a hash, so it fits in a file name.

        Returns:
            The id itself when it is short enough.
        """
        if len(test.encode()) <= cls.LONGEST_ID:
            return test
        class_name, method = test.rsplit(".", 1)
        class_name, method = (
            class_name.encode()[:120].decode(errors="ignore"),
            method.encode()[:60].decode(errors="ignore"),
        )
        return f"{class_name}.{method}~{hashlib.sha256(test.encode()).hexdigest()[:16]}"

    def write(self, out: Path) -> Recording:
        """Write a recording with `frames.jsonl`. Each exchange goes to the record of the test that started last.

        The recording fills a hidden folder next to `out` first, so a failed import leaves nothing behind.

        Returns:
            The recording.

        Raises:
            ValueError: If a file of the run is missing.
        """
        for name in self.FILES:
            if not (self.folder / name).is_file():
                raise ValueError(f"{self.folder}: the run has no {name}, so it is no {self.name} run")
        trace, exchanges = self.trace(), self.exchanges()
        self.check(trace, exchanges)
        starts = sorted(trace.starts, key=lambda start: start[0])
        times = [ns for ns, _ in starts]
        owned: dict[str, list[Exchange]] = defaultdict(list)
        for exchange in exchanges:
            at = bisect.bisect_right(times, exchange.sent_ns or 0)
            owned[starts[max(at - 1, 0)][1]].append(exchange)
        # A staging folder left by an import that was killed goes first.
        staging, claimed = out.parent / f".{out.name}.importing", False
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        try:
            recording = Recording(staging)
            recording.write_meta({"imported_from": str(self.folder), "helper": self.name})
            for test in dict.fromkeys(test for _, test in starts):
                record = RecordedTest(JavaTest.from_id(self.safe_id(test)), trace.outcomes[test], 0.0, owned[test])
                recording.save(record)
            frames = [replace(frame, test=self.safe_id(frame.test)) if frame.test else frame for frame in trace.frames]
            FrameFile(staging / "frames.jsonl").write(frames)

            # The empty folder claims the name, since a rename would replace an empty folder someone else made.
            out.mkdir()
            claimed = True
            staging.rename(out)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            if claimed:
                out.rmdir()
            raise
        return Recording(out)

    def check(self, trace: Trace, exchanges: list[Exchange]) -> None:
        """Stop on a result that only a misread trace gives.

        Raises:
            ValueError: If tests ran without a body frame, a frame has no name, or every request sent while a body
                ran falls under shared.
        """
        bodies = sorted((frame.start_ns, frame.end_ns) for frame in trace.frames if frame.kind is FrameKind.BODY)
        if not bodies and any(outcome is not Outcome.SKIPPED for outcome in trace.outcomes.values()):
            raise ValueError(f"{self.folder}: tests ran but the trace has no test body, so it can't be split")
        nameless = [frame for frame in trace.frames if not (frame.test if frame.kind is FrameKind.BODY else frame.hook)]
        if nameless:
            raise ValueError(f"{self.folder}: a {nameless[0].kind} frame has no name, so the import misreads the run")
        starts = [start for start, _ in bodies]
        inside = []
        for placed in HookSplit.join(trace.frames, exchanges).placed:
            at = placed.exchange.sent_ns or 0
            index = bisect.bisect_right(starts, at) - 1
            if index >= 0 and at < bodies[index][1]:
                inside.append(placed.place)
        if inside and set(inside) == {FrameKind.SHARED.value}:
            raise ValueError(f"{self.folder}: all {len(inside)} requests sent while a test body ran fall under shared")


class JavaAgentRun(HelperRun):
    """A run of the JUnit agent: `hoist-events.tsv` and `proxy.jsonl`."""

    name = "java-agent"
    FILES = ("hoist-events.tsv", "proxy.jsonl")
    KINDS: ClassVar[dict[str, FrameKind]] = {
        "body": FrameKind.BODY,
        "beforeEach": FrameKind.BEFORE_TEST,
        "afterEach": FrameKind.AFTER_TEST,
        "beforeAll": FrameKind.SHARED,
        "afterAll": FrameKind.SHARED,
        "construct": FrameKind.SHARED,
    }
    # The rows the agent of the research run writes. A `plan` row has the class in its phase column.
    PHASES: ClassVar[dict[str, set[str]]] = {
        "agent": {"start"},
        "class": {"start"},
        "test": {"start", "end"},
        "shuffle": {"done", "error"},
    }
    OUTCOMES: ClassVar[dict[str, Outcome]] = {
        "SUCCESSFUL": Outcome.PASSED,
        "FAILED": Outcome.FAILED,
        "ABORTED": Outcome.SKIPPED,
    }

    def trace(self) -> Trace:
        """Pair start and end events. The agent logs a constructor before its test starts, so it counts as shared.

        Returns:
            The trace. A `skip` row says the agent left a hook out, so it makes no frame.

        Raises:
            ValueError: If a time is not a whole number.
        """
        path = self.folder / "hoist-events.tsv"
        trace = Trace(path)
        classes: dict[str, list[str]] = defaultdict(list)
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            text, kind, phase, callback, current, thread, *detail = [*line.split("\t"), ""]
            if not text.isdigit():
                raise ValueError(f"{path}:{number}: ns is not a whole number: {text!r}")
            ns = int(text)
            test = "" if current == "-" else current.replace("#", ".")
            phases = self.PHASES.get(kind, {"start", "end", "skip"} if kind in self.KINDS else set())
            if kind != "plan" and phase not in phases and not (kind == "class" and phase.startswith("end")):
                raise ValueError(
                    f"{path}:{number}: the import does not know the row {kind} {phase}, so another helper wrote it"
                )
            if kind == "class" and phase == "start":
                classes[thread].append(current)
            elif kind == "class":
                self._leave(classes, thread, current)
            elif kind == "test" and phase == "start":
                trace.start_test(ns, test, number, thread)
            elif kind == "test":
                trace.end_test(test, self.OUTCOMES.get(detail[0], Outcome.ERROR), thread=thread)
            elif kind in self.KINDS and phase == "start":
                frame_kind = self.KINDS[kind]
                shared = frame_kind is FrameKind.SHARED
                group = (classes[thread] or [""])[-1] if shared else test.rsplit(".", 1)[0]
                hook = "" if frame_kind is FrameKind.BODY or callback == "-" else callback
                frame = Frame(frame_kind, hook, "" if shared else test, group, ns, ns, thread)
                trace.open((kind, callback, thread), number, frame)
            elif kind in self.KINDS and phase == "end":
                trace.close((kind, callback, thread), number, ns, "" if self.KINDS[kind] is FrameKind.SHARED else test)
        unended = [name for stack in classes.values() for name in stack]
        if unended:
            raise ValueError(f"{path}: the class {unended[0]} never ended, so the run was cut off")
        return trace.finish()

    @staticmethod
    def _leave(classes: dict[str, list[str]], thread: str, name: str) -> None:
        """Take a class off the stack it is on, its own thread first, since a class may end on another thread."""
        for stack in [classes[thread], *classes.values()]:
            if name in stack:
                del stack[len(stack) - 1 - stack[::-1].index(name)]
                return

    def exchanges(self) -> list[Exchange]:
        """Read the proxy rows, leaving out requests that got no answer.

        Returns:
            The exchanges.
        """
        path = self.folder / "proxy.jsonl"
        found = []
        for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
            row = json.loads(line) if line.strip() else {}
            if "exchange" in row:
                found.append(Exchange.from_dict({**row["exchange"], "sent_ns": self.whole(row["ns"], path, number)}))
        return found


class PytestPluginRun(HelperRun):
    """A run of the pytest plugin: `events.jsonl` and `exchanges.jsonl`."""

    name = "pytest-plugin"
    FILES = ("events.jsonl", "exchanges.jsonl")
    SHAPES: ClassVar[set[tuple[str, str | None]]] = {("collection", None), ("result", None)}

    # The path ends at the last `.py::` before any bracket. A class may hold brackets, the function name can't.
    NODE = re.compile(
        r"(?P<path>[^\[]*\.py)::(?P<classes>(?:[^:\[\]]+(?:\[[^\]]*\])?::)*)(?P<function>[^:\[\]]+)(?P<parameters>\[.*\])?"
    )
    OUTCOMES: ClassVar[dict[str, Outcome]] = {
        "passed": Outcome.PASSED,
        "failed": Outcome.FAILED,
        "skipped": Outcome.SKIPPED,
    }

    @staticmethod
    def _escape(text: str) -> str:
        """Hide `%`, `.`, `/` and `:` the way a URL does, so a test id splits at the right dot and `::`.

        Returns:
            The text.
        """
        return text.replace("%", "%25").replace(".", "%2E").replace("/", "%2F").replace(":", "%3A")

    @classmethod
    def test_id(cls, node: str) -> str:
        """Turn a pytest node id into a test id, like `t.test_a::T.test_b[0%2E5]` for `t/test_a.py::T::test_b[0.5]`.

        Returns:
            The test id, which `node_id` turns back.

        Raises:
            ValueError: If the node is not in a Python file.
        """
        match = cls.NODE.fullmatch(node)
        if match is None:
            raise ValueError(f"not a test in a Python file: {node}")
        module = ".".join(cls._escape(part) for part in match["path"].removesuffix(".py").split("/"))
        classes = [cls._escape(name) for name in match["classes"].split("::")[:-1]]
        method = cls._escape(match["function"] + (match["parameters"] or ""))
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

        Raises:
            ValueError: If a collected test never ran and the run did not stop early on purpose.
        """
        path = self.folder / "events.jsonl"
        trace = Trace(path)
        last = ""
        collected: list[str] = []
        suppressed: set[tuple[str, str]] = set()
        for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
            if not line.strip():
                continue
            event = json.loads(line)
            self.whole(event["ns"], path, number)
            shape = (event["event"], event.get("phase"))
            fixture = shape[1] in ("setup", "teardown") and {"key", "scope"} <= event.keys()
            if shape not in self.SHAPES and not (shape[0] in ("start", "end") and (shape[1] == "body" or fixture)):
                raise ValueError(
                    f"{path}:{number}: the import does not know this row, so another helper wrote it: {line[:150]}"
                )
            test = self.test_id(event["test"]) if event.get("test") else ""
            if event["event"] == "collection":
                collected = [self.test_id(node) for node in event["order"]]
            if test and test != last:
                trace.start_test(event["ns"], test, number)
                last = test
            if event["event"] == "result":
                final = event["when"] == "teardown"
                trace.end_test(test, self.OUTCOMES.get(event["outcome"], Outcome.ERROR), final)

                # A node that runs again after its teardown is a new run.
                last = "" if final else last
            key = (event.get("phase", ""), event.get("key") or test)
            if event["event"] == "end" and (key in suppressed) != bool(event.get("suppressed")):
                raise ValueError(f"{path}:{number}: a suppressed start with an ordinary end, or the other way round")
            if event.get("suppressed"):
                (suppressed.add if event["event"] == "start" else suppressed.discard)(key)
            if event["event"] not in ("start", "end") or event.get("suppressed"):
                continue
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
        never = [test for test in collected if test not in trace.outcomes]
        failed = {Outcome.FAILED, Outcome.ERROR} & set(trace.outcomes.values())
        if never and self.stopped_early and not failed:
            raise ValueError(f"{path}: --stopped-early, but no test failed, so the run was cut off instead")
        if never and not self.stopped_early:
            raise ValueError(
                f"{path}: {len(never)} of {len(collected)} collected tests never ran, so the run stopped early or was"
                " cut off. Pass --stopped-early to import the tests that ran, such as after `pytest -x`."
            )
        return trace.finish()

    def exchanges(self) -> list[Exchange]:
        """Read the proxy rows, leaving out requests that got no answer.

        Returns:
            The exchanges.
        """
        path = self.folder / "exchanges.jsonl"
        found = []
        for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), start=1):
            row = json.loads(line) if line.strip() else {}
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
            found.append(Exchange(request, response, self.whole(row["arrival_ns"], path, number, "arrival_ns")))
        return found


HELPERS: dict[str, type[HelperRun]] = {helper.name: helper for helper in (JavaAgentRun, PytestPluginRun)}
