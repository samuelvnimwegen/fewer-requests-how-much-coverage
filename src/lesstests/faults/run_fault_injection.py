"""Run paired tests and save the evidence for each family."""

import hashlib
import json
import os
import sqlite3
import subprocess
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from dataclasses import asdict, dataclass
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Self
from uuid import uuid4

from lesstests.api_traffic.api_specification import ApiDescription
from lesstests.faults.fault_injector import ProxyFault
from lesstests.faults.fault_types import FaultFamily
from lesstests.faults.plan_fault_injection import FaultPlan as FaultPlan
from lesstests.faults.plan_fault_injection import FaultTrial as FaultTrial
from lesstests.privacy import write_private
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, JvmRunner, JvmSettings, Outcome, Overlay
from lesstests.subject.lane import Lane
from lesstests.subject.subjects import (
    Connection,
    LiveSubject,
    MavenJUnit,
    MavenTestNg,
    Runners,
    Subject,
    SuiteCatalog,
)

CATCHES = ("assertion failure", "client error")
SUPPORT = Path(__file__).parents[1] / "support"


@dataclass(slots=True)
class FaultSession:
    """One service and the isolated JVMs that call it."""

    connection: Connection
    runner: JvmRunner
    api: ApiDescription
    scratch: Path
    testng: bool

    @staticmethod
    def subject(meta: dict[str, Any]) -> Subject:
        """Find the subject of a recording, if fault-run can reset it and hook into its client.

        Returns:
            The subject as the recording's suite runs.

        Raises:
            ValueError: If the subject is a live API or the suite runs JUnit 5 under Maven.
        """
        subject = SuiteCatalog.recorded(meta)
        if isinstance(subject, LiveSubject):
            raise ValueError("This measurement needs a resettable subject and an instrumented client")
        if isinstance(subject.toolchain, MavenJUnit):
            suite = meta.get("suite")
            raise ValueError(
                f"fault-run has no hook yet for the {suite} suite of {subject.name}, which runs JUnit 5 under Maven"
            )
        return subject

    @classmethod
    @contextmanager
    def open(cls, plan: FaultPlan, output: Path, env: dict[str, str]) -> Generator[Self, None, None]:
        """Start the instrumented client and service.

        Yields:
            The session after compilation.

        Raises:
            ValueError: If the recorded client changed, or the recording is one fault-run can't take.
            RuntimeError: If another service owns the container names.
        """
        recording = Recording(Path(plan.recording))
        meta = recording.meta()
        subject = cls.subject(meta)
        api = ApiDescription.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        connection = subject.connect(env)
        with TemporaryDirectory(dir=output) as scratch:
            root = Path(scratch)
            testng = isinstance(subject.toolchain, MavenTestNg)
            module = "src/test/java" if testng else "fineract-client-feign/src/main/java"
            helpers = ["FaultEvidence.java", "FaultListener.java" if testng else "FaultInterceptor.java"]
            overlays = [Overlay(SUPPORT / h, f"{module}/lesstests/{h}") for h in helpers]
            if testng:
                connection.settings = connection.settings.merged(JvmSettings(listeners=("lesstests.FaultListener",)))
            else:
                target = f"{module}/org/apache/fineract/client/feign/FineractFeignClientConfig.java"
                source = (recording.project_folder / target).read_text()
                builder = ".client(getOrCreateHttpClient())"
                if source.count(builder) != 1:
                    raise ValueError("Cannot identify the Fineract HTTP client builder")
                patched = root / Path(target).name
                wrapper = ".client(lesstests.FaultInterceptor.wrap(getOrCreateHttpClient()))"
                patched.write_text(source.replace(builder, wrapper))
                overlays.append(Overlay(patched, target))
            project = subject.toolchain.project(recording.project_folder, root / "project", tuple(overlays))
            project.prepare()
            runner = Runners.of(subject, project, root / "reports", connection.settings)
            with connection.proxy:
                name = Lane.current().name(f"lesstests-{subject.name}")
                existing = subprocess.check_output(["docker", "ps", "-a", "--format", "{{.Names}}"], text=True)
                if {name, Lane.current().name(f"lesstests-{subject.name}-db")}.intersection(existing.splitlines()):
                    raise RuntimeError(f"Existing {name} containers must be checked before starting")
                try:
                    connection.service.start()
                    yield cls(connection, runner, api, root, testng)
                finally:
                    connection.service.stop()

    def run(self, family: FaultFamily, test: str, control: bool) -> dict[str, Any]:
        """Return one solo JVM result.

        Returns: Its outcome and receipt after a reset.
        """
        token = uuid4().hex
        fault = ProxyFault(self.api, family, token, control)
        proxy = self.connection.proxy
        self.connection.service.reset()
        path = self.scratch / token
        self.connection.settings.properties.update(
            {"lesstests.execution": token, "lesstests.test": test, "lesstests.evidence": str(path)}
        )
        proxy.arm(fault)
        try:
            result = self.runner.run(JavaTest.from_id(test))
        finally:
            proxy.arm(None)
        traffic, errors = proxy.log.take()
        events = path.read_text().splitlines() if path.exists() else []
        failures = [line.split("\t", 2) for line in events if "\t" in line]
        expected_exit = int(self.testng and result.outcome == Outcome.FAILED)
        normal = result.exit_code == expected_exit and events.count("finished") == 1
        received = bool(fault.hit and fault.sent and fault.receipt in events and not errors)
        verdict, reason = "not applied", "No completed call phase delivery and client receipt"
        if received:
            verdict, reason = "unresolved", "Inconsistent outcome, failure phase or JVM exit"
            if normal and result.outcome == Outcome.PASSED and not failures:
                verdict, reason = "passed", ""
            elif normal and result.outcome == Outcome.FAILED and failures and events[0] == fault.receipt:
                kinds = {failure[0] for failure in failures}
                if len(kinds) == 1 and failures[0][0] in CATCHES:
                    verdict, reason = failures[0][0], ""
        hit = fault.hit
        return {
            **asdict(result),
            "execution": token,
            "applied": received and not control,
            "receipt": received,
            "sent": fault.sent,
            "failures": failures,
            "reset": "before each solo JVM",
            "call_requests": sum(e.request.headers.get("X-Lesstests-Execution") == token for e in traffic),
            "errors": errors,
            "verdict": verdict,
            "reason": reason,
            "target": hit.exchange.request.target if hit else None,
            "edits": [asdict(e) for e in hit.edits] if hit and not control else [],
        }

    def pair(self, family: FaultFamily, test: str, confirm: bool = True) -> dict[str, Any]:
        """Return the paired measurement.

        Returns: Both arms and the confirmation evidence.
        """
        control = self.run(family, test, True)
        if control["verdict"] != "passed":
            reason = control["reason"] or control["verdict"]
            return dict(control=control, applied=False, verdict="not applied", excluded=reason)
        row = self.run(family, test, False)
        row["control"] = control
        if confirm and row["verdict"] in CATCHES:
            repeat = self.pair(family, test, confirm=False)
            row["confirmation"] = repeat

            # A message can hold a value of one JVM, like an object hash, so only kind and class must repeat.
            kinds = [[f[:2] for f in r.get("failures", [])] for r in (repeat, row)]
            if repeat["verdict"] != row["verdict"] or kinds[0] != kinds[1]:
                row.update(verdict="unresolved", reason="Catch did not repeat under a passing control")
        return row


@dataclass(slots=True)
class FaultRun:
    """Checkpoint pairs and publish each completed family."""

    plan: FaultPlan
    folder: Path

    @staticmethod
    def _write(path: Path, data: Any) -> None:
        temporary = path.with_suffix(".tmp")
        write_private(temporary, json.dumps(data, indent=1))
        temporary.replace(path)

    def identity(self, env: dict[str, str]) -> str:
        """Identify the experiment inputs. `FaultSession.subject` refuses a recording fault-run can't take.

        Returns:
            A digest for resume.
        """
        recording = Recording(Path(self.plan.recording))
        meta = recording.meta()
        subject = FaultSession.subject(meta)
        tags = subject.meta().values()
        images = subprocess.check_output(["docker", "image", "inspect", "--format", "{{.Id}}", *tags])
        java = subprocess.check_output(["java", "-version"], stderr=subprocess.STDOUT)
        names = "JAVA_HOME JAVA_TOOL_OPTIONS JDK_JAVA_OPTIONS DOCKER_HOST DOCKER_CONTEXT"
        settings = {k: os.getenv(k) for k in names.split()}
        facts = [self.plan.to_dict(), version("lesstests"), env, settings]
        digest = hashlib.sha256(json.dumps(facts, sort_keys=True).encode() + images + java)
        paths = [Path(meta["spec"]), recording.folder / "meta.json", *recording.tests_folder.glob("*.json")]
        paths.extend(recording.project_folder.rglob("*"))
        paths.extend([*SUPPORT.iterdir(), *SUPPORT.parent.rglob("*.py")])
        for path in sorted(p for p in paths if p.is_file()):
            with path.open("rb") as stream:
                digest.update(os.fsencode(path) + b"\0" + hashlib.file_digest(stream, "sha256").digest())
        return digest.hexdigest()

    def run(self, connect: Callable[[], AbstractContextManager[FaultSession]], gate: bool, identity: str) -> None:
        """Resume a matching measurement.

        Raises:
            ValueError: If existing evidence has a different identity.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            lock = stack.enter_context(closing(sqlite3.connect(self.folder / "run.lock", timeout=0)))
            lock.execute("BEGIN IMMEDIATE")
            marker = self.folder / "identity.json"
            if marker.exists() and json.loads(marker.read_text()) != identity:
                raise ValueError("The plan, recording, tool or runtime changed")
            # A stop during the first identity write can leave its temporary file before any evidence exists.
            initial = {"run.lock", "run.lock-journal"}
            temporary = marker.with_suffix(".tmp")
            if temporary.is_file() and not temporary.is_symlink():
                initial.add(temporary.name)
            if not marker.exists() and set(os.listdir(self.folder)) - initial:
                raise ValueError("Existing results have no matching identity")
            self._write(marker, identity)
            stopped = False
            session = None
            rows = []
            summary = {"planned": len(self.plan.trials), "test_limit": self.plan.test_limit, "families": rows}
            path = self.folder / "kills.json"
            published = -1

            def publish() -> None:
                nonlocal published
                if published != len(rows):
                    self._write(path, summary)
                    published = len(rows)

            # Rebuild saved families together. Publish the last complete prefix even on an interrupted resume.
            stack.callback(publish)
            for index, trial in enumerate(self.plan.trials, 1):
                checkpoint = self.folder / f"family-{index}.json"
                pairs = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}
                updated = False
                for test in (t for t in trial.tests if t not in pairs):
                    publish()
                    if stopped:
                        return
                    session = session or stack.enter_context(connect())
                    pairs[test] = session.pair(trial.family, test)
                    self._write(checkpoint, pairs)
                    updated = True
                caught = [t for t in trial.tests if pairs[t]["verdict"] in CATCHES]
                verdicts = {p["verdict"] for p in pairs.values() if not p.get("excluded")}
                fallback = "not caught by the sampled tests" if verdicts == {"passed"} else "unresolved"
                verdict = next((k for k in CATCHES if k in verdicts), fallback)

                # A fault changes one answer per run. The repeat runs of a catch are not counted.
                changed = sum(bool(p.get("sent") and p.get("edits")) for p in pairs.values())
                row = dict(family=trial.family.to_dict(), caught=caught, verdict=verdict, changed_answers=changed)
                rows.append({**row, "pairs": checkpoint.name})
                if updated or (gate and index == 20):
                    publish()
                if index <= 20:
                    print(f"Family {index}: {verdict}, {changed} changed answers", flush=True)
                if index == 20:
                    mix = Counter(r["verdict"] for r in rows)
                    print(f"First 20 families: {dict(mix)}", flush=True)
                    if gate and (mix["unresolved"] == 20 or mix["client error"] >= 18):
                        stopped = True
                        print("Gate stopped further executions on this evidence.", flush=True)
