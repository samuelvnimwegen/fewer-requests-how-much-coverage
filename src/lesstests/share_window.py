"""Answer every call of a frozen timing stage inside the director's exclusive window.

The arm work itself sits behind an ArmRunner, because how a replay starts its service is still a choice of method.
"""

import csv
import fcntl
import functools
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from lesstests.share_preserve import Preservation


class ArmRunner(Protocol):
    """Prepare, run and stop one arm of one suite."""

    def prepare(self, suite: str, arm: str, workdir: Path) -> None:
        """Start a fresh service and proxy for the arm, outside the clock."""
        ...

    def health(self) -> dict:
        """Wait for the service to answer.

        Returns:
            The readiness polls with their attempts.
        """
        ...

    def warmup(self) -> None:
        """Send one untimed check request."""
        ...

    def execute(self, suite: str, arm: str) -> dict:
        """Run the arm workload. The adapter's clock surrounds this call.

        Returns:
            The machinery fields of the receipt and the folder of the test records under "records".
        """
        ...

    def stop(self) -> None:
        """Remove the service and proxy."""
        ...


@dataclass(slots=True)
class Hardware:
    """Record the machine and software that a stage ran on."""

    image: str
    run: object = subprocess.check_output

    def capture(self):
        """Read CPU, cores, memory, kernel, Docker, Java, Python and the image digest.

        Returns:
            The facts as strings and numbers.
        """

        def output(*args):
            return self.run(list(args), stderr=subprocess.STDOUT, text=True).strip()

        cpu = next(
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        )
        return {
            "cpu": cpu,
            "cores": os.cpu_count(),
            "memory": Path("/proc/meminfo").read_text().splitlines()[0],
            "kernel": platform.release(),
            "docker": output("docker", "version", "--format", "{{.Server.Version}}"),
            "java": output("java", "-version"),
            "python": sys.version,
            "image": output("docker", "image", "inspect", "--format", "{{.Id}}", self.image),
        }


@dataclass(slots=True)
class Window:
    """The director's window marker and the machine lock that the director holds alone."""

    marker: Path
    machine_lock: Path

    def verify(self):
        """Refuse to work outside an open window.

        Raises:
            RuntimeError: When the marker is missing or the machine lock is not held exclusively.
        """
        if not self.marker.exists():
            raise RuntimeError(f"No timing window: {self.marker} is missing")
        if not self.exclusive():
            raise RuntimeError("The machine lock is not held exclusively")

    def exclusive(self):
        """Check that a shared request on the machine lock would wait.

        Returns:
            True when someone holds the lock exclusively.
        """
        with self.machine_lock.open("a") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(stream, fcntl.LOCK_UN)
            return False


@dataclass(slots=True)
class GateLog:
    """Read the gate log for grants that overlap a timed run."""

    path: Path
    required: bool = False

    @staticmethod
    def span(start, end):
        """Read a gate row's stamps as the widest interval they allow.

        The gate writes whole seconds, so a stamp without a fraction stands for its whole second.

        Returns:
            The earliest start and the first instant after the row's end.
        """
        first = datetime.fromisoformat(start.replace("Z", "+00:00"))
        if not end:
            return first, datetime.max.replace(tzinfo=UTC)
        last = datetime.fromisoformat(end.replace("Z", "+00:00"))
        return first, last + (timedelta(seconds=1) if "." not in end else timedelta.resolution)

    def overlapping(self, start, end):
        """List every grant that may have been live between two exact UTC stamps, both ends included.

        Returns:
            The gate log rows whose interval meets the given one.

        Raises:
            FileNotFoundError: When a required gate log is missing, since no log is no evidence.
        """
        if not self.path.exists():
            if self.required:
                raise FileNotFoundError(f"Gate log {self.path} is missing")
            return []
        begin = datetime.fromisoformat(start.replace("Z", "+00:00"))
        finish = datetime.fromisoformat(end.replace("Z", "+00:00"))
        with self.path.open() as stream:
            rows = list(csv.DictReader(stream))
        return [r for r in rows if (s := self.span(r["start_utc"], r["end_utc"]))[0] <= finish and s[1] > begin]


@dataclass(slots=True)
class References:
    """The gated full controls and the accepted forest of one suite."""

    full1: Path
    full2: Path
    forest: Path
    listed: frozenset = frozenset()
    isolated: tuple = ()

    @staticmethod
    def load(folder):
        """Read one record per test.

        Returns:
            Records keyed by test.
        """
        return {f.stem: json.loads(f.read_text()) for f in sorted(Path(folder).glob("*.json"))}

    @staticmethod
    def digest(paths):
        """Hash files in name order.

        Returns:
            A sha256 hex digest over names and contents.
        """
        hasher = hashlib.sha256()
        for path in sorted(paths):
            hasher.update(path.name.encode() + b"\0" + path.read_bytes())
        return hasher.hexdigest()

    def identities(self, forest=None):
        """Name the plan and the controls by their content.

        Returns:
            The plan digest, the digests of both controls and of the isolated repeats, and the frozen listed tests.
        """
        return (
            self.digest([Path(forest or self.forest)]),
            [
                *(
                    {"path": str(p), "sha256": self.digest(list(p.glob("*.json")))}
                    for p in (self.full1, self.full2, *self.isolated)
                ),
                {"listed": sorted(self.listed)},
            ],
        )

    def preservation(self):
        """Build the comparison of an arm against these controls.

        Returns:
            A Preservation with full1 as reference, full2 as mask source and the learned masks of the listed tests.
        """
        full1, full2 = self.load(self.full1), self.load(self.full2)
        extra = [self.load(folder) for folder in self.isolated]
        masks = {
            test: Preservation.learn([full1[test], full2[test], *(runs[test] for runs in extra if test in runs)])
            for test in self.listed
        }
        return Preservation(full1, full2, frozenset(self.listed), masks)


@dataclass(slots=True)
class Reservation:
    """Check the director's record of who holds the machine against the live process, lock and boot.

    The record is written by the director's wrapper before the stage and gets released_utc at the end.
    """

    path: Path
    job: str
    stage: str

    @staticmethod
    def started(pid):
        """Read a process's start time in clock ticks since boot, which tells a reused pid apart.

        Returns:
            Field 22 of /proc/<pid>/stat as an int.
        """
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat.rsplit(")", 1)[1].split()[19])

    @staticmethod
    def boot():
        """Read this boot's identity.

        Returns:
            The kernel's boot id.
        """
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    @classmethod
    def describe(cls, reservation_id, job, stage, pid, lock, acquired):
        """Write down a reservation the way the wrapper should, for one holder process and one lock file.

        Returns:
            The record as a dict.
        """
        info = Path(lock).stat()
        return {
            "reservation_id": reservation_id,
            "job": job,
            "stage": stage,
            "boot_id": cls.boot(),
            "stage_pid": os.getpid(),
            "stage_start": cls.started(os.getpid()),
            "holder_pid": pid,
            "holder_start": cls.started(pid),
            "lock_path": str(lock),
            "lock_device": [os.major(info.st_dev), os.minor(info.st_dev)],
            "lock_inode": info.st_ino,
            "acquired_utc": acquired,
        }

    @staticmethod
    def ancestors():
        """List this process and its parents up to init.

        Returns:
            The pids from this process upward.
        """
        chain, pid = [], os.getpid()
        while pid > 0:
            chain.append(pid)
            status = Path(f"/proc/{pid}/status").read_text()
            pid = int(next(line.split()[1] for line in status.splitlines() if line.startswith("PPid:")))
        return chain

    def read(self, wait=5.0):
        """Read the record, giving the wrapper a few seconds to add the stage child it has just started.

        Returns:
            The record as a dict.

        Raises:
            RuntimeError: When the record is missing.
        """
        if not self.path.exists():
            raise RuntimeError(f"Reservation record {self.path} is missing")
        record = json.loads(self.path.read_text())
        deadline = time.monotonic() + wait
        while "stage_pid" not in record and not record.get("released_utc") and time.monotonic() < deadline:
            time.sleep(0.05)
            record = json.loads(self.path.read_text())
        return record

    def verify(self, method=None, lock=None, reservation_id=None):
        """Fail closed unless the record names a live holder on this boot that owns the exclusive lock over this stage.

        Args:
            method: The digest of the stage's own method identity, which the record must name when given.
            lock: The machine lock the window is configured with. The record must name this file by device and inode.
            reservation_id: The reservation this stage started under. Every later check must name the same one.

        Returns:
            The checked record, for the receipts.

        Raises:
            RuntimeError: When the record is missing, released, for another job, stage, boot, method, lock or
                reservation, or does not match the live holder, the stage child and the lock.
        """
        record = self.read()
        needed = ("reservation_id", "job", "stage", "boot_id", "holder_pid", "holder_start", "lock_path")
        if any(not record.get(key) for key in (*needed, "lock_device", "lock_inode", "acquired_utc")):
            raise RuntimeError("Reservation record lacks a field")
        if record.get("released_utc"):
            raise RuntimeError("Reservation was released")
        if (record["job"], record["stage"]) != (self.job, self.stage):
            raise RuntimeError(f"Reservation is for {record['job']} {record['stage']}, not this stage")
        if method is not None and record.get("method_identity") != method:
            raise RuntimeError("Reservation names another method identity than this checkout's digest")
        if record["boot_id"] != self.boot():
            raise RuntimeError("Reservation is from another boot")
        pid = record["holder_pid"]
        if not Path(f"/proc/{pid}").exists() or self.started(pid) != record["holder_start"]:
            raise RuntimeError("Reservation holder is not the live process it names")
        chain = self.ancestors()
        if pid not in chain:
            raise RuntimeError("Reservation holder is not this stage or one of its parents")
        if reservation_id is not None and record["reservation_id"] != reservation_id:
            raise RuntimeError("Reservation is not the one this stage started under")
        if lock is not None:
            # The stage proves the configured machine lock is held, not whatever file the record happens to name.
            info = Path(lock).stat()
            if [os.major(info.st_dev), os.minor(info.st_dev)] != record["lock_device"] or info.st_ino != record[
                "lock_inode"
            ]:
                raise RuntimeError("Reservation names another lock than the window's machine lock")
        if os.environ.get("WINDOW_RESERVATION_ID") != record["reservation_id"]:
            raise RuntimeError("This stage was not started by the wrapper under the recorded reservation_id")
        child, child_start = record.get("stage_pid"), record.get("stage_start")
        if not child or child not in chain or not Path(f"/proc/{child}").exists() or self.started(child) != child_start:
            raise RuntimeError("This stage is not the wrapper's recorded stage child or one of its descendants")
        if lock is None:
            info = Path(record["lock_path"]).stat()
            if [os.major(info.st_dev), os.minor(info.st_dev)] != record["lock_device"] or info.st_ino != record[
                "lock_inode"
            ]:
                raise RuntimeError("Reservation lock file is not the one recorded")
        device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
        held = [line.split() for line in Path("/proc/locks").read_text().splitlines()]
        if not any(
            f[1] == "FLOCK" and f[3] == "WRITE" and f[4] == str(pid) and f[5] == device for f in held if len(f) > 5
        ):
            raise RuntimeError("Reservation holder does not hold the exclusive lock")
        return {**record, "verified_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")}


@dataclass(slots=True)
class DockerJournal:
    """Read the Docker daemon journal of a window after it ends, so no clock pays for it.

    The daemon logs a network join with the container's name each time a container starts or restarts. That catches
    a container that starts and stops between two docker ps listings. A container without a network is not seen.
    """

    path: Path

    @staticmethod
    def nanoseconds(stamp):
        """Read an ISO UTC stamp with any fraction as integer nanoseconds, so no bound is rounded.

        Returns:
            Nanoseconds since the epoch.
        """
        whole, _, fraction = stamp.rstrip("Z").partition(".")
        seconds = int(datetime.fromisoformat(whole).replace(tzinfo=UTC).timestamp())
        return seconds * 10**9 + int((fraction + "0" * 9)[:9])

    def capture(self, start, end):
        """Save the daemon journal from a second before start to a second after end.

        Returns:
            The path of the saved journal.
        """
        since = datetime.fromtimestamp(self.nanoseconds(start) // 10**9 - 1, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        until = datetime.fromtimestamp(self.nanoseconds(end) // 10**9 + 2, UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        with self.path.open("w") as stream:
            command = ["journalctl", "-u", "docker", "--since", since, "--until", until, "--no-pager", "-o", "json"]
            subprocess.run([*command, "--output-fields=MESSAGE"], check=True, stdout=stream)
        return self.path

    def starts(self):
        """List every container start or restart in the journal.

        Returns:
            Dicts with the daemon's own stamp and the container name.
        """
        found = []
        for line in self.path.read_text().splitlines():
            message = json.loads(line).get("MESSAGE")
            if not isinstance(message, str) or 'msg="sbJoin' not in message:
                continue
            fields = dict(part.split("=", 1) for part in message.split() if "=" in part and not part.startswith("'"))
            if "ep" in fields and "time" in fields:
                found.append({"time": fields["time"].strip('"'), "name": fields["ep"]})
        return found

    def foreign(self, start, end, own):
        """List starts of other containers between two exact stamps, both ends included.

        Returns:
            The starts whose container is not one of ours.
        """
        low, high = self.nanoseconds(start), self.nanoseconds(end)
        return [e for e in self.starts() if e["name"] not in own and low <= self.nanoseconds(e["time"]) <= high]


@dataclass(slots=True)
class MethodIdentity:
    """Pin the timing erratum, the runner scripts and the tool revision that a window runs under."""

    files: tuple
    repo: Path

    @staticmethod
    def digest(identity):
        """Fold a method identity into one sha256, the string the reservation record must name.

        The canonical form is one line per entry, "file <path>", a tab and the file's sha256, for each file sorted by
        path, then "tool_commit", a tab and the commit, then "tool_dirty", a tab and true or false. Each line ends in
        a newline, and the text is encoded as UTF-8.

        Returns:
            The hex digest.
        """
        lines = [f"file {name}\t{value}\n" for name, value in sorted(identity.get("files", {}).items())]
        lines.append(f"tool_commit\t{identity.get('tool_commit', '')}\n")
        lines.append(f"tool_dirty\t{str(bool(identity.get('tool_dirty'))).lower()}\n")
        return hashlib.sha256("".join(lines).encode()).hexdigest()

    def capture(self):
        """Hash each method file and read the tool's commit.

        Returns:
            The digest of every file, the tool commit and whether its checkout had changes.
        """

        def git(*args):
            done = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True)
            return done.stdout.strip() if done.returncode == 0 else ""

        return {
            "files": {str(p): hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in self.files},
            "tool_commit": git("rev-parse", "HEAD"),
            "tool_dirty": bool(git("status", "--porcelain")),
        }


def utc():
    """Read the clock of the wall to the microsecond, so no gate check rounds an arm's start or finish.

    Returns:
        The exact UTC time as an ISO stamp.
    """
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sealing(step):
    """Seal the attempt's terminal sidecar when the wrapped step raises, then let the error go on.

    Every adapter step the stage calls between the gate start and the receipt is wrapped, so one place covers them.

    Returns:
        The decorator.
    """

    def wrap(method):
        @functools.wraps(method)
        def run(self, *args, **kwargs):
            try:
                return method(self, *args, **kwargs)
            except BaseException as error:
                self.seal(step, error)
                raise

        return run

    return wrap


@dataclass(slots=True)
class WindowAdapter:
    """Every call that timing.Stage makes, for the E2a arms."""

    runner: ArmRunner
    window: Window
    gate: GateLog
    references: dict
    hardware_facts: Hardware
    containers: object = None
    sleep: object = time.sleep
    load: object = field(default=lambda: os.getloadavg()[0])
    clock: object = time.monotonic
    now: object = utc
    wait_seconds: int = 60
    started: str = ""
    method: dict = field(default_factory=dict)
    accepted: object = None
    starts: Path | None = None
    start_id: str = ""
    attempt: Path | None = None
    journal: object = None
    own: frozenset = frozenset()
    pinned: dict = field(default_factory=dict)
    deferred: list = field(default_factory=list)
    reservation: object = None
    held: dict = field(default_factory=dict)
    identity: object = None
    reservation_id: str = None
    checks: list = field(default_factory=list)

    def __post_init__(self):
        """List running containers through Docker unless a caller gives another source."""
        if self.containers is None:
            self.containers = lambda: subprocess.check_output(
                ["docker", "ps", "--format", "{{.Names}}"], text=True
            ).split()

    @sealing("verify_window")
    def verify_window(self):
        """Refuse to go on outside the window."""
        self.window.verify()

    def hardware(self):
        """Record the machine.

        Returns:
            The facts of Hardware.capture.
        """
        return self.hardware_facts.capture()

    def window_readiness_and_wait(self):
        """Check the window, then wait one minute without timing anything.

        Returns:
            The start record that the stage stores.

        Raises:
            RuntimeError: When a container is up at the window start.
        """
        start = self.now()
        self.window.verify()
        self.hold("window_start")
        foreign = self.containers()
        if foreign:
            raise RuntimeError(f"Containers up at the window start: {foreign}")
        self.sleep(self.wait_seconds)
        self.start_id = start
        record = {
            "start": start,
            "start_id": start,
            "exclusive": True,
            "readiness": {"containers": [], "marker": str(self.window.marker)},
            "reservation": str(self.window.machine_lock),
            "wait_seconds": self.wait_seconds,
            "method_identity": self.method,
            "reservation_record": self.held,
            "reservation_checks": list(self.checks),
        }
        if self.starts is not None:
            # The stage keeps one window file and a resume rewrites it, so each start also gets a file of its own.
            self.starts.mkdir(parents=True, exist_ok=True)
            name = start.replace(":", "").replace(".", "")
            with (self.starts / f"window-start-{name}.json").open("x") as stream:
                json.dump(record, stream, indent=1)
        return record

    @sealing("inventory")
    def no_other_container(self):
        """Refuse to go on while any container is up between arms.

        Raises:
            RuntimeError: When a container is up.
        """
        names = self.containers()
        if names:
            raise RuntimeError(f"Containers up between arms: {names}")

    def gate_start(self):
        """Note the start of the arm for the gate log check.

        Returns:
            The UTC stamp.
        """
        # A failing clock read must not leave the last attempt's start in place for a later seal to rewrite.
        self.started = ""
        self.started = self.now()
        # The folder is known only once preparation starts, so a failure before it leaves no stale folder behind.
        self.attempt, self.checks = None, []
        # The sidecar exists from the opening of the attempt. Later steps only rewrite it.
        self.terminal(self.started, "", "open")
        return self.started

    @sealing("gate_end")
    def gate_end(self, start):
        """Note the end of the attempt, then check the gate log and the Docker journal, so both cover teardown.

        Returns:
            The UTC stamp.

        Raises:
            RuntimeError: When a gate grant overlaps the attempt, or the journal shows a foreign start or is incomplete.
        """
        end = self.now()
        begin = self.started or start
        try:
            self.guarded("gate_end", self.hold, "gate_end")
        finally:
            self.terminal(begin, end, "gate_end")
        grants = self.gate.overlapping(begin, end)
        decision = None if grants else self.journal_check(begin, end)
        rejected = bool(grants) or (decision is not None and decision["decision"] != "clean")
        if rejected and self.attempt is not None:
            # The stage stores an empty gate end when this raises, so the bounds and the findings are kept here.
            self.attempt.mkdir(parents=True, exist_ok=True)
            kept = {"start": begin, "end": end, "rows": grants, "journal": decision}
            (self.attempt / "gate-end.json").write_text(json.dumps(kept, indent=1))
        if grants:
            raise RuntimeError(f"Gate grants overlap the attempt through teardown: {[g.get('job') for g in grants]}")
        if rejected:
            if decision["decision"] == "foreign":
                raise RuntimeError(f"Foreign container start in the attempt: {decision['foreign']}")
            raise RuntimeError(f"Docker journal evidence missing or incomplete: {decision['capture']}")
        return end

    def journal_check(self, start, end):
        """Read the daemon journal of this attempt after its teardown, outside the clock, and judge it now.

        The exact span, how the capture went and the decision are saved before any raise. Each attempt starts our
        service fresh, so a journal without that start in the span, or one that cannot be read, is incomplete.

        Returns:
            The decision record, or None when no journal is wired.
        """
        if self.journal is None or self.attempt is None:
            return None
        self.attempt.mkdir(parents=True, exist_ok=True)
        decision = {"span": [start, end], "capture": "ok", "own": [], "foreign": [], "decision": "clean"}
        try:
            journal = self.journal(self.attempt / "docker-journal.jsonl", start, end)
            low, high = DockerJournal.nanoseconds(start), DockerJournal.nanoseconds(end)
            inside = [e for e in journal.starts() if low <= DockerJournal.nanoseconds(e["time"]) <= high]
        except Exception as error:
            decision.update(capture=f"{type(error).__name__}: {error}", decision="incomplete")
        else:
            decision["own"] = [e for e in inside if e["name"] in self.own]
            decision["foreign"] = [e for e in inside if e["name"] not in self.own]
            if decision["foreign"]:
                decision["decision"] = "foreign"
            elif not decision["own"]:
                decision.update(capture="no start of our own service in the span", decision="incomplete")
        (self.attempt / "journal-decision.json").write_text(json.dumps(decision, indent=1))
        return decision

    @sealing("idle")
    def idle(self):
        """Wait outside the clock until the one minute load is under 1.

        Returns:
            The load that let the arm go on.
        """
        while (load := self.load()) >= 1:
            self.sleep(60)
        return load

    @sealing("load_now")
    def load_now(self):
        """Read the one minute load.

        Returns:
            The load.
        """
        return self.load()

    def pin(self, suite, identity):
        """Hold every full and shared arm of a suite to the identity of the first one, across attempts and resumes.

        An arm that differs fails verification, so the unchanged stage applies its frozen retry rule to it.

        Raises:
            RuntimeError: When the accepted build, the controls, the listed set or the method differ.
        """
        held = self.pinned.setdefault(suite, identity)
        if held != identity:
            changed = sorted(k for k in identity if identity[k] != held.get(k))
            raise RuntimeError(f"Arm identity of {suite} differs from the pinned one in {changed}")

    @staticmethod
    def pin_from(receipts):
        """Read the identity that the accepted build and earlier valid arms ran under, for a resume or for stage 2.

        Returns:
            The identity per suite.

        Raises:
            ValueError: When a valid receipt lacks its identity, or two valid receipts of one suite disagree.
        """
        pinned = {}
        for path in receipts:
            receipt = json.loads(Path(path).read_text())
            observation = receipt.get("observation", {})
            if not receipt.get("valid"):
                continue
            if not (
                observation.get("accepted_plan")
                and observation.get("reference_controls")
                and observation.get("method_identity", {}).get("files")
            ):
                raise ValueError(f"Valid receipt {Path(path).name} lacks its identity fields")
            suite = Path(path).name.split(".")[1]
            identity = {
                "plan": observation["accepted_plan"],
                "controls": observation["reference_controls"],
                "method": observation["method_identity"],
            }
            if pinned.setdefault(suite, identity) != identity:
                raise ValueError(f"Earlier valid arms of {suite} ran under two identities")
        return pinned

    def keep(self, step, error):
        """Write what the runner saw to the attempt folder when a step fails, since the stage keeps only the reason."""
        if self.attempt is None:
            return
        self.attempt.mkdir(parents=True, exist_ok=True)
        path = self.attempt / "failure-evidence.json"
        kept = json.loads(path.read_text()) if path.exists() else []
        evidence = getattr(self.runner, "evidence", None)
        kept.append(
            {
                "step": step,
                "at": self.now(),
                "error": f"{type(error).__name__}: {error}",
                "polls": getattr(error, "polls", None),
                "evidence": evidence() if evidence is not None else None,
                "window_start_id": self.start_id,
                "reservation": self.held,
            }
        )
        path.write_text(json.dumps(kept, indent=1))

    def guarded(self, step, call, *args):
        """Run one runner step and keep its evidence if it fails.

        Returns:
            What the step returns.
        """
        try:
            return call(*args)
        except Exception as error:
            if step == "execute":
                # The stage closes its clock only after this unwinds, so the write waits for the teardown.
                self.deferred.append((step, error))
            else:
                self.keep(step, error)
            raise

    def hold(self, step):
        """Hash the method files again, then check the reservation record, failing closed, and log the check.

        The fresh digest must equal the one pinned at the start and the one the record names. A dirty tool checkout
        is refused, since its digest cannot say which bytes ran.

        Raises:
            RuntimeError: When the checkout is dirty, a method file or the tool commit changed, or the record fails.
        """
        check = {"step": step, "at": utc(), "reservation_id": None, "ok": False}
        self.checks.append(check)
        try:
            fresh = self.identity.capture() if self.identity is not None else self.method
            check["method_digest"] = MethodIdentity.digest(fresh)
            if self.identity is not None and (fresh.get("tool_dirty") or self.method.get("tool_dirty")):
                raise RuntimeError("The tool checkout has changes that are not committed")
            if check["method_digest"] != MethodIdentity.digest(self.method):
                raise RuntimeError("A method file or the tool commit changed since the method was pinned")
            if self.reservation is not None:
                lock = getattr(self.window, "machine_lock", None)
                self.held = self.reservation.verify(check["method_digest"], lock, self.reservation_id)
                self.reservation_id = self.reservation_id or self.held["reservation_id"]
                check["reservation_id"] = self.held["reservation_id"]
                check["record"] = self.held
            check["ok"] = True
        except Exception as error:
            check["error"] = f"{type(error).__name__}: {error}"
            raise

    def seal(self, step, error):
        """Rewrite the terminal sidecar now, since the stage skips gate_end when a cleanup step raises."""
        self.checks.append({"step": step, "at": utc(), "ok": False, "error": f"{type(error).__name__}: {error}"})
        if self.started:
            self.terminal(self.started, utc(), step)

    def terminal(self, begin, end, ended_by):
        """Write the attempt's reservation checks to a sidecar on every outcome, linked by its gate start.

        ended_by is gate_end on the normal path. Any other value names the step that cut the attempt short.
        """
        kept = {
            "gate_start": begin,
            "gate_end": end,
            "ended_by": ended_by,
            "window_start_id": self.start_id,
            "reservation_id": self.reservation_id,
            "attempt": str(self.attempt) if self.attempt is not None else None,
            "checks": self.checks,
        }
        folders = [self.starts / "attempt-reservations"] if self.starts is not None else []
        if self.attempt is not None:
            folders.append(self.attempt)
        for folder in folders:
            folder.mkdir(parents=True, exist_ok=True)
            name = "reservation-terminal.json" if folder == self.attempt else f"{begin.replace(':', '')}.json"
            (folder / name).write_text(json.dumps(kept, indent=1))

    def preflight(self, suite, arm):
        """Check an arm's identity against the pin before its service starts, also after a build or a resume.

        pin raises when the accepted build, the controls, the listed set or the method differ.
        """
        if arm == "build" or self.accepted is None or suite not in self.references:
            return
        forest = self.accepted(suite)
        if forest is None:
            return
        plan, controls = self.references[suite].identities(forest)
        self.pin(suite, {"plan": plan, "controls": controls, "method": self.method})

    @sealing("prepare")
    def prepare(self, suite, arm, workdir):
        """Check the arm's identity, then hand the preparation to the runner."""
        self.attempt = Path(workdir)
        self.guarded("prepare", self.hold, "before_arm")
        self.guarded("prepare", self.preflight, suite, arm)
        self.guarded("prepare", self.runner.prepare, suite, arm, workdir)

    @sealing("health")
    def health(self):
        """Hand the readiness check to the runner.

        Returns:
            The runner's readiness record.
        """
        return self.guarded("health", self.runner.health)

    @sealing("warmup")
    def warmup(self):
        """Hand the untimed check request to the runner."""
        self.guarded("warmup", self.runner.warmup)

    def execute(self, suite, arm):
        """Run the arm. The stage opens and closes the clock around this call.

        Only the workload and two wall clock reads happen here. The runner's bookkeeping waits for finish.

        Returns:
            The runner's receipt with the UTC bounds of the workload.
        """
        began = self.now()
        observation = dict(self.guarded("execute", self.runner.execute, suite, arm))
        observation["workload_utc"] = [began, self.now()]
        return observation

    def finish(self, observation):
        """Let the runner list containers, write costs and scan records after the clock.

        Returns:
            The runner's completed receipt.
        """
        done = getattr(self.runner, "finish", None)
        return done(observation) if done is not None else observation

    @sealing("verify_observation")
    def verify_observation(self, suite, arm, observation):
        """Add the plan and control identities, the grants of the run and the preservation deltas.

        A full or shared arm stands on the forest of a valid build only. A build's own forest is named, never promoted.

        Returns:
            The completed receipt.

        Raises:
            RuntimeError: When no valid build forest exists, or the arm ran a forest with another digest.
        """
        observation = self.finish(observation)
        refs = self.references[suite]
        if arm == "build":
            forest = observation.get("forest") or refs.forest
        else:
            forest = self.accepted(suite) if self.accepted is not None else refs.forest
            if forest is None:
                raise RuntimeError(f"No valid build forest for {suite}")
        plan, controls = refs.identities(forest)
        if arm != "build" and observation.get("forest_digest", plan) != plan:
            raise RuntimeError(f"The {arm} arm ran another forest than the accepted build's")
        identity = {"plan": plan, "controls": controls, "method": self.method}
        if arm == "build":
            # Builds run before any arm, so a later construction attempt replaces the pin of an earlier one.
            self.pinned[suite] = identity
        else:
            self.pin(suite, identity)
        result = {
            **observation,
            "accepted_plan": plan,
            "reference_controls": controls,
            "foreign_gate_grants": self.gate.overlapping(self.started, self.now()),
            "method_identity": self.method,
            "window_start_id": self.start_id,
            "reservation": self.held,
        }
        evidence = getattr(self.runner, "evidence", None)
        if evidence is not None:
            # Erratum C asks for the readiness polls and the warm up result, kept per preparation.
            result["preparation_evidence"] = evidence()
        if arm != "build":
            rule, observed = refs.preservation(), References.load(observation["records"])
            triggering, logged = rule.split(observed)
            result["preservation_differences"] = triggering
            result["listed_seen_differences"] = logged
            result["listed_log"] = rule.listed_log(observed)
        else:
            result.setdefault("preservation_differences", [])
        return result

    @sealing("check_machinery")
    def check_machinery(self, observation):
        """Refuse a receipt that lacks a machinery field.

        Raises:
            ValueError: When a field the stage reads is missing, or the receipt names no method identity.
        """
        needed = (
            "harness_exit",
            "expected_tests",
            "ran_tests",
            "timeouts",
            "connection_errors",
            "failed_resets",
            "failed_health_checks",
            "foreign_containers_start",
            "foreign_containers_end",
            "foreign_containers_during",
            "foreign_gate_grants",
            "preservation_differences",
        )
        missing = [key for key in needed if key not in observation]
        if missing:
            raise ValueError(f"Receipt lacks {missing}")
        if not observation.get("method_identity", {}).get("files"):
            raise ValueError("Receipt does not name the timing erratum and the runner revision (method_identity)")

    @sealing("stop")
    def stop(self):
        """Hand the teardown to the runner, then write the evidence of a failed workload, after its clock."""
        try:
            self.runner.stop()
        finally:
            while self.deferred:
                self.keep(*self.deferred.pop(0))
