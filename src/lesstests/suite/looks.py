"""Measure which isolated changes to recorded answers make each test fail."""

import hashlib
import json
import os
import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lesstests.privacy import write_private
from lesstests.repair.runner import CommandRunner
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.replay import Probe, Replay
from lesstests.suite.report import Document
from lesstests.suite.routes import RouteShapes

MISSING = "no usable report"
STOPPED = "error or skip"
SILENT = "no request arrived"


@dataclass
class Evidence:
    """The pending groups and the measured changes for one test."""

    test: str
    groups: deque[Probe] = field(default_factory=deque)
    reason: str = ""
    counts: Counter[str] = field(default_factory=Counter)
    checks: list[dict[str, Any]] = field(default_factory=list)
    deferred: int = 0

    @property
    def remaining(self) -> int:
        """The number of edits still waiting for a verdict."""
        return self.deferred + sum(len(group.changes) for group in self.groups)

    @property
    def missing(self) -> int:
        """The number of edits without a usable report, also when the unchanged run already had none."""
        return self.remaining if self.reason == f"unchanged replay: {MISSING}" else self.counts[MISSING]

    def record(self, probe: Probe, outcome: str, run: int) -> None:
        """Split groups that did not pass and keep only failures of single edits."""
        size = len(probe.changes)
        if size > 1 and outcome in {"failed", "replay diverged", STOPPED}:
            middle = size // 2
            halves = [
                Probe(probe.index, half, stopped=outcome == STOPPED)
                for half in (probe.changes[:middle], probe.changes[middle:])
            ]
            groups = [*self.groups, *halves] if outcome == STOPPED else [*halves, *self.groups]
            self.groups = deque(sorted(groups, key=lambda group: group.turn))
        elif outcome == "failed":
            self.checks.append({"answer": probe.index + 1, "run": run, **probe.changes[0].to_dict()})
        elif outcome == "passed" and size > 1:
            self.counts["passed together"] += size
        else:
            self.counts[outcome] += size

    def summary(self) -> dict[str, Any]:
        """Describe exclusions and separate untried edits from passing ones.

        Returns:
            The row for the JSON report.
        """
        return {
            "reason": self.reason,
            "checks": self.checks,
            "outcomes": dict(self.counts),
            "untried": self.remaining,
        }


@dataclass
class Looks:
    """Replay each passing test with its own runner and compare the results."""

    runner: CommandRunner
    replay: Replay
    variable: str
    url: bool

    def run(self, path: Path, out: Path) -> str:
        """Check unchanged tests first, then share the remaining runs across them.

        Returns:
            A warning if some changes had no usable report, else an empty text.

        Raises:
            ValueError: If the runner settings or recording cannot be used.
        """
        start = time.monotonic()
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", self.variable):
            raise ValueError("Give a valid environment variable for the API address.")
        command = self.runner.command
        if not (("{tests}" in command or "{file}" in command) and ("{report}" in command or "{reports}" in command)):
            raise ValueError("Give --run with {tests} or {file} and {report} or {reports}.")
        if self.replay.upstream and not self.replay.upstream.port:
            raise ValueError("Set --upstream to the API port, from 1 to 65535.")
        self.recording = SuiteRecording.load(path)
        if any(call.incomplete_upload for call in self.recording.calls):
            raise ValueError("looks cannot replay an incomplete upload.")
        if any(call.status == 101 for call in self.recording.calls):
            raise ValueError("looks cannot replay a WebSocket.")
        unanswered = {call.test for call in self.recording.calls if call.status is None}
        if unanswered and unanswered.issuperset(call.test for call in self.recording.calls):
            raise ValueError("looks cannot replay a request without an answer.")
        if any(call.service for call in self.recording.calls):
            raise ValueError("The looks replay accepts only a single API without named services.")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        shapes = RouteShapes.learn(self.recording.calls)
        rows = [Evidence(test) for test in self.recording.tests]
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        with self.replay:
            port = self.replay.port
            value = f"http://127.0.0.1:{port}" if self.url else str(port)
            self.runner.environment = {**os.environ, self.variable: value}
            self.runner.strict = True
            limit = self.runner.max_runs
            ready: deque[Evidence] = deque()
            sizes: dict[tuple[str, str, bytes], int] = {}
            outcomes: set[str] = set()
            tried = 0
            for row in rows:
                if row.test in self.recording.incomplete_requests:
                    row.reason = "incomplete request"
                    continue
                if row.test in unanswered:
                    row.reason = "request without an answer"
                    continue
                if row.test in self.recording.mixed_rows:
                    row.reason = "data rows mixed by a retry"
                    continue
                calls = self.recording.by_test[row.test]
                if not self.recording.passed(row.test) or not calls:
                    row.reason = "did not pass" if calls else "no requests"
                    continue
                # Five tests without any request show that the suite does not use the given address.
                astray = tried >= 5 and outcomes == {SILENT}
                # Reserve a first edit for every test that passes both controls.
                if astray or limit is not None and self.runner.runs + 3 + len(ready) > limit:
                    row.reason = "not tried" if astray else "run limit"
                    # The count depends on the method, coding and answer bytes. No edit will run for these tests.
                    for call in calls:
                        key = call.method, call.codings[1], call.answer_body
                        if key not in sizes:
                            sizes[key] = sum(len(g.changes) for g in Probe.groups(0, shapes.operation(call), call))
                        row.deferred += sizes[key]
                    continue
                for index, call in enumerate(calls):
                    row.groups.extend(Probe.groups(index, shapes.operation(call), call))
                row.groups = deque(sorted(row.groups, key=lambda group: group.turn))
                tried += 1
                for _ in range(2):
                    outcome = self._run(row.test)
                    outcomes.add(outcome)
                    if outcome != "passed":
                        row.reason = f"unchanged replay: {outcome}"
                        break
                else:
                    ready.append(row)
            turns: list[deque[Evidence]] = [ready, deque(), deque()]
            while any(turns) and (limit is None or self.runner.runs < limit):
                row = next(turn for turn in turns if turn).popleft()
                probe = row.groups.popleft()
                row.record(probe, self._run(row.test, probe), self.runner.runs)
                if row.groups:
                    turns[row.groups[0].turn].append(row)

        return self._write(out, digest, rows, time.monotonic() - start)

    def _run(self, test: str, probe: Probe | None = None) -> str:
        self.replay.reset()
        self.replay.calls = self.recording.by_test[test]
        self.replay.probe = probe
        red = self.runner([test])
        _, errors = self.replay.log.take()
        if not (errors or probe or red is None or self.replay.diverged or self.replay.index):
            return SILENT
        if errors or self.replay.diverged or (red is not None and self.replay.index != len(self.replay.calls)):
            return "replay diverged"
        if red is None:
            return STOPPED if self.runner.stopped else MISSING
        return "failed" if red else "passed"

    @staticmethod
    def _changes(count: int) -> str:
        return f"{count} change" if count == 1 else f"{count} changes"

    def _write(self, out: Path, digest: str, rows: list[Evidence], seconds: float) -> str:
        data = {
            "recording_sha256": digest,
            "mode": "live" if self.replay.upstream else "replay",
            "runs": self.runner.runs,
            "max_runs": self.runner.max_runs,
            "seconds": round(seconds, 3),
            "tests": {row.test: row.summary() for row in rows},
        }
        write_private(out / "looks.json", json.dumps(data, indent=1))
        doc = Document(self.recording)
        doc.text("Changes that made a test fail", 1)
        summary = (
            f"{self.runner.runs} runs in {seconds:.1f} seconds. "
            f"{sum(len(row.checks) for row in rows)} single changes caused failures. "
            f"{sum(row.remaining for row in rows)} changes left untried."
        )
        excluded = Counter(row.reason for row in rows if row.reason)
        tested = len(rows) - excluded.total()
        coverage = f"Tried changes on {tested} of {len(rows)} tests."
        if excluded:
            coverage += " Excluded " + ", ".join(f"{n} ({reason})" for reason, n in excluded.items()) + "."
        print(summary)
        print(coverage)
        print(f"Read {out / 'looks.md'} for exclusions and changes that could not be judged.")
        doc.text(summary)
        doc.text(coverage)
        astray = not tested and excluded[f"unchanged replay: {SILENT}"]
        if astray:
            line = (
                f"No request arrived at the address in {self.variable}. Let the tests read it for every call. "
                "A suite that calls its app in process cannot use looks."
            )
            print(line)
            doc.text(line)
        if stopped := sum(row.counts[STOPPED] for row in rows):
            line = f"{self._changes(stopped)} ended in an error or skip and could not be judged."
            print(line)
            doc.text(line)
        warning = ""
        if missing := sum(row.missing for row in rows):
            warning = (
                f"{self._changes(missing)} had no usable report, so {out / 'looks.json'} can miss checks. "
                f"See the logs in {self.runner.folder}."
            )
            doc.text(warning)
        limited = [row for row in rows if row.reason in {"", "run limit"}]
        if not astray and any(row.reason or row.remaining for row in limited):
            left = sum(row.remaining for row in limited)
            line = (
                f"The limit of {self.runner.max_runs} runs was reached before {self._changes(left)} "
                f"{'was' if left == 1 else 'were'} tried alone."
            )
            if hidden := sum(len(group.changes) for row in limited for group in row.groups if group.stopped):
                line += (
                    f" {hidden} of them {'was' if hidden == 1 else 'were'} in a group that ended in an error or skip."
                )
            line += " Raise --max-runs and use a new output folder to try more changes."
            print(line)
            doc.text(line)
        if any(row.checks for row in rows):
            doc.text("Use reduce with --looks pointing to this looks.json to keep the observed checks.")
        doc.text("Setup or parsing can also fail. Passing groups may hide checks. An untried change tells us nothing.")
        doc.text("Single changes that caused failures", 2)
        doc.table(
            ["Test", "Answer", "Operation", "Command", "Status", "JSON path", "Change", "Run"],
            (
                [
                    row.test,
                    c["answer"],
                    c["operation"],
                    c["command"] or "",
                    c["status"],
                    json.dumps(c["path"]),
                    c["change"],
                    c["run"],
                ]
                for row in rows
                for c in row.checks
            ),
        )
        doc.text("All tests and exclusions", 2)
        doc.table(
            ["Test", "Excluded because", "Failures", "Other outcomes by change", "Untried"],
            (
                [
                    row.test,
                    row.reason,
                    len(row.checks),
                    ", ".join(f"{n} {k}" for k, n in row.counts.items()),
                    row.remaining,
                ]
                for row in rows
            ),
        )
        write_private(out / "looks.md", "\n".join(doc.markdown))
        return warning
