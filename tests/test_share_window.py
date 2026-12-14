import fcntl
import json
import subprocess

import pytest

from lesstests.share_preserve import Preservation
from lesstests.share_window import GateLog, MethodIdentity, References, Window, WindowAdapter


def record(name, outcome="passed", checks=("a",), status=200, date="x", target="/"):
    return {
        "test": name,
        "outcome": outcome,
        "checks": list(checks),
        "errors": [],
        "exchanges": [
            {
                "request": {"method": "GET", "target": target, "headers": [], "body": {"text": ""}},
                "response": {"status": status, "reason": "OK", "headers": [["Date", date]], "body": {"text": "{}"}},
            }
        ],
    }


def write(folder, records):
    folder.mkdir(parents=True)
    for r in records:
        (folder / (r["test"] + ".json")).write_text(json.dumps(r))
    return folder


def test_preservation_names_kinds_and_masks_noise():
    keep = Preservation({"t": record("t", date="1")}, {"t": record("t", date="2")})
    assert keep.deltas({"t": record("t", date="3")}) == []
    lost = keep.deltas({"t": record("t", outcome="failed", checks=())})
    assert [d["kind"] for d in lost] == ["assertion", "outcome"]
    with pytest.raises(ValueError):
        keep.deltas({"u": record("u")})


def test_window_needs_marker_and_exclusive_lock(tmp_path):
    lock = tmp_path / "machine.lock"
    window = Window(tmp_path / "TIMING-WINDOW", lock)
    with pytest.raises(RuntimeError):
        window.verify()
    window.marker.touch()
    with pytest.raises(RuntimeError):
        window.verify()
    with lock.open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        window.verify()


def test_gate_log_overlap(tmp_path):
    log = tmp_path / "LOG.csv"
    log.write_text("start_utc,end_utc,job\n2026-12-14T01:00:00Z,2026-12-14T01:10:00Z,e1\n")
    gate = GateLog(log)
    assert len(gate.overlapping("2026-12-14T01:05:00Z", "2026-12-14T01:20:00Z")) == 1
    assert gate.overlapping("2026-12-14T01:11:00Z", "2026-12-14T01:20:00Z") == []


def test_gate_log_uses_exact_inclusive_bounds(tmp_path):
    log = tmp_path / "LOG.csv"
    log.write_text(
        "start_utc,end_utc,job\n"
        "2026-12-14T01:00:00Z,2026-12-14T01:00:04Z,before\n"
        "2026-12-14T01:00:05Z,2026-12-14T01:00:05Z,same-second\n"
        "2026-12-14T01:00:09Z,2026-12-14T01:00:09Z,close\n"
        "2026-12-14T01:00:10Z,2026-12-14T01:00:11Z,after\n"
        "2026-12-14T01:00:07.500000Z,2026-12-14T01:00:08.250000Z,exact\n"
        "2026-12-14T01:00:06Z,,open\n"
    )
    found = GateLog(log).overlapping("2026-12-14T01:00:05.400000Z", "2026-12-14T01:00:09.600000Z")
    assert [r["job"] for r in found] == ["same-second", "close", "exact", "open"]
    assert GateLog(log).overlapping("2026-12-14T01:00:08.250000Z", "2026-12-14T01:00:08.250000Z")[0]["job"] == "exact"


class Runner:
    def __init__(self, records):
        self.records = records
        self.calls = []

    def prepare(self, suite, arm, workdir):
        self.calls.append("prepare")

    def health(self):
        return {"polls": ["ready"]}

    def warmup(self):
        self.calls.append("warmup")

    def execute(self, suite, arm):
        return {
            "records": str(self.records),
            "harness_exit": 0,
            "expected_tests": ["t"],
            "ran_tests": ["t"],
            "timeouts": 0,
            "connection_errors": 0,
            "failed_resets": 0,
            "failed_health_checks": 0,
            "foreign_containers_start": [],
            "foreign_containers_end": [],
            "foreign_containers_during": [],
        }

    def stop(self):
        self.calls.append("stop")

    def evidence(self):
        return [{"polls": [{"at": 0.0, "result": 200}], "warmup": {"status": 200, "exchanges": 1}}]


def test_adapter_receipt_and_waits(tmp_path):
    refs = References(
        write(tmp_path / "f1", [record("t", date="1")]),
        write(tmp_path / "f2", [record("t", date="2")]),
        tmp_path / "forest.json",
    )
    refs.forest.write_text("[]")
    arm = write(tmp_path / "arm", [record("t", outcome="failed")])
    loads = iter([1.5, 0.4])
    slept = []
    adapter = WindowAdapter(
        Runner(arm),
        Window(tmp_path / "w", tmp_path / "l"),
        GateLog(tmp_path / "none.csv"),
        {"s": refs},
        None,
        containers=lambda: [],
        sleep=slept.append,
        load=lambda: next(loads),
        now=lambda: "2026-12-14T01:00:00Z",
        method=MethodIdentity((arm / "t.json",), tmp_path).capture(),
    )
    assert adapter.idle() == 0.4 and slept == [60]
    adapter.gate_start()
    receipt = adapter.verify_observation("s", "shared", adapter.execute("s", "shared"))
    adapter.check_machinery(receipt)
    assert receipt["foreign_gate_grants"] == []
    assert receipt["preparation_evidence"][0]["warmup"]["status"] == 200
    assert receipt["listed_log"] == []
    assert list(receipt["method_identity"]["files"]) == [str(arm / "t.json")]
    with pytest.raises(ValueError, match="method"):
        adapter.check_machinery({**receipt, "method_identity": {}})
    assert [d["kind"] for d in receipt["preservation_differences"]] == ["outcome"]
    assert len(receipt["accepted_plan"]) == 64 and len(receipt["reference_controls"]) == 3
    with pytest.raises(ValueError):
        adapter.check_machinery({})


def test_adapter_refuses_containers(tmp_path):
    adapter = WindowAdapter(None, None, None, {}, None, containers=lambda: ["lesstests-vampi"])
    with pytest.raises(RuntimeError):
        adapter.no_other_container()


def test_build_receipt_names_the_forest_the_rounds_run(tmp_path):
    refs = References(
        write(tmp_path / "f1", [record("t")]), write(tmp_path / "f2", [record("t")]), tmp_path / "old.json"
    )
    new = tmp_path / "new.json"
    new.write_text('{"trees": []}')
    adapter = WindowAdapter(
        None,
        None,
        GateLog(tmp_path / "none.csv"),
        {"s": refs},
        None,
        containers=lambda: [],
        now=lambda: "2026-12-14T01:00:00Z",
    )
    receipt = adapter.verify_observation("s", "build", {"forest": str(new)})
    assert receipt["accepted_plan"] == References.digest([new])
    assert refs.forest == tmp_path / "old.json"


def test_only_an_accepted_build_forest_feeds_an_arm(tmp_path):
    refs = References(write(tmp_path / "f1", [record("t")]), write(tmp_path / "f2", [record("t")]), None)
    forest = tmp_path / "forest.json"
    forest.write_text('{"trees": []}')
    accepted = {}
    adapter = WindowAdapter(
        None, None, GateLog(tmp_path / "none.csv"), {"s": refs}, None, containers=lambda: [], accepted=accepted.get
    )
    arm = {"records": str(write(tmp_path / "arm", [record("t")]))}
    with pytest.raises(RuntimeError, match="No valid build forest"):
        adapter.verify_observation("s", "full", arm)
    accepted["s"] = forest
    with pytest.raises(RuntimeError, match="another forest"):
        adapter.verify_observation("s", "shared", {**arm, "forest_digest": "0" * 64})
    receipt = adapter.verify_observation("s", "shared", {**arm, "forest_digest": References.digest([forest])})
    assert receipt["accepted_plan"] == References.digest([forest])


def test_rule_five_spares_only_a_listed_test_with_a_seen_trace():
    reference = {"t": record("t", date="1"), "u": record("u", date="1")}
    control = {"t": record("t", outcome="skipped", checks=(), status=500), "u": record("u", date="2")}
    rule = Preservation(reference, control, frozenset({"t"}))
    triggering, logged = rule.split({"t": record("t", outcome="skipped", checks=(), status=500), "u": record("u")})
    assert {d["test"] for d in logged} == {"t"} and triggering == []
    triggering, logged = rule.split({"t": record("t", outcome="failed"), "u": record("u")})
    assert {d["test"] for d in triggering} == {"t"} and logged == []


def test_listed_mask_learns_only_from_same_outcome_isolated_runs():
    full1 = record("t", outcome="skipped", checks=(), status=500, date="1")
    full2 = record("t", date="2")
    repeat = record("t", date="3")
    mask = Preservation.learn([full1, full2, repeat])
    assert mask == {(0, "header", "date"): ("GET", "/", 200)}
    rule = Preservation({"t": full1}, {"t": full2}, frozenset({"t"}), {"t": mask})
    triggering, logged = rule.split({"t": record("t", date="4")})
    assert triggering == [] and {d["test"] for d in logged} == {"t"}
    triggering, logged = rule.split({"t": record("t", checks=("b",), date="4")})
    assert {d["test"] for d in triggering} == {"t"}
    assert Preservation.learn([full1, full2]) == {}


def test_references_learn_masks_from_the_isolated_repeat(tmp_path):
    refs = References(
        write(tmp_path / "f1", [record("t", outcome="skipped", checks=(), status=500, date="1")]),
        write(tmp_path / "f2", [record("t", date="2")]),
        tmp_path / "forest.json",
        frozenset({"t"}),
        (write(tmp_path / "rep", [record("t", date="3")]),),
    )
    refs.forest.write_text("[]")
    assert refs.preservation().masks == {"t": {(0, "header", "date"): ("GET", "/", 200)}}
    assert len(refs.identities()[1]) == 4
    assert refs.identities()[1][-1] == {"listed": ["t"]}


def test_a_changed_request_triggers_even_with_the_same_answers():
    reference = {"t": record("t", date="1"), "u": record("u", date="1")}
    control = {"t": record("t", outcome="skipped", checks=(), status=500), "u": record("u", date="2")}
    rule = Preservation(reference, control, frozenset({"t"}), {"t": {(0, "header", "date")}})
    moved = {"t": record("t", date="3", target="/other"), "u": record("u", target="/other")}
    triggering, logged = rule.split(moved)
    assert {d["test"] for d in triggering if d["kind"] == "request"} == {"t", "u"}
    assert logged == []


def test_health_check_returns_every_poll(monkeypatch):
    import urllib.error
    import urllib.request
    from types import SimpleNamespace

    from lesstests.subject.service import Address, HealthCheck

    answers = iter([urllib.error.URLError("refused"), SimpleNamespace(status=503), SimpleNamespace(status=200)])

    class Answer:
        def __init__(self, url, timeout):
            item = next(answers)
            if isinstance(item, Exception):
                raise item
            self.status = item.status

        def __enter__(self):
            return self

        def __exit__(self, *rest):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", Answer)
    monkeypatch.setattr("time.sleep", lambda s: None)
    polls = HealthCheck(Address("127.0.0.1", 1), "/", 5.0).wait("svc")
    assert [p["result"] for p in polls] == ["URLError", 503, 200]


def test_docker_journal_names_foreign_starts_inside_exact_bounds(tmp_path):
    from lesstests.share_window import DockerJournal

    def line(stamp, name):
        message = f'time="{stamp}" level=info msg="sbJoin: gwep4 x" eid=1 ep={name} net=bridge'
        return json.dumps({"MESSAGE": message})

    journal = tmp_path / "journal.jsonl"
    journal.write_text(
        "\n".join(
            [
                line("2026-12-14T01:00:00.999999999Z", "early"),
                line("2026-12-14T01:00:01.000000000Z", "at-start"),
                line("2026-12-14T01:00:02.000000000Z", "lesstests-vampi"),
                line("2026-12-14T01:00:03.500000000Z", "at-end"),
                line("2026-12-14T01:00:03.500000001Z", "late"),
                json.dumps({"MESSAGE": 'time="2026-12-14T01:00:02Z" level=info msg="ignoring event" container=ab'}),
            ]
        )
    )
    found = DockerJournal(journal).foreign("2026-12-14T01:00:01Z", "2026-12-14T01:00:03.5Z", {"lesstests-vampi"})
    assert [e["name"] for e in found] == ["at-start", "at-end"]


def test_listed_log_keeps_raw_changes_choice_and_decision():
    reference = {"t": record("t", outcome="skipped", checks=(), status=500, date="1"), "u": record("u")}
    control = {"t": record("t", date="2"), "u": record("u")}
    rule = Preservation(reference, control, frozenset({"t"}), {"t": {(0, "header", "date")}})
    log = rule.listed_log({"t": record("t", date="3"), "u": record("u")})
    assert [(e["test"], e["decision"], e["matched"]) for e in log] == [("t", "seen", "control")]
    assert ["0", "header", "date"] in log[0]["raw"]["control"] and log[0]["mask"] == [["0", "header", "date"]]
    same = rule.listed_log({"t": record("t", outcome="failed", date="3"), "u": record("u")})
    assert same[0]["decision"] == "triggers" and same[0]["matched"] is None


def test_adapter_keeps_bookkeeping_out_of_the_clock_and_checks_the_gate_through_teardown(tmp_path):
    events = []

    class Lean:
        def execute(self, suite, arm):
            events.append("execute")
            return {"work": "done"}

        def finish(self, observation):
            events.append("finish")
            return {**observation, "finished": True}

    log = tmp_path / "LOG.csv"
    log.write_text("start_utc,end_utc,job\n")
    stamps = iter(["2026-12-14T01:00:00.1Z", "2026-12-14T01:00:01.0Z", "2026-12-14T01:00:02.0Z"])
    adapter = WindowAdapter(Lean(), None, GateLog(log), {}, None, containers=lambda: [], now=lambda: next(stamps))
    observed = adapter.execute("s", "full")
    assert events == ["execute"] and observed["workload_utc"] == ["2026-12-14T01:00:00.1Z", "2026-12-14T01:00:01.0Z"]
    assert adapter.finish(observed)["finished"] and events == ["execute", "finish"]
    adapter.started = "2026-12-14T01:00:00.0Z"
    log.write_text("start_utc,end_utc,job\n2026-12-14T01:00:02Z,2026-12-14T01:00:02Z,other\n")
    with pytest.raises(RuntimeError, match="teardown"):
        adapter.gate_end(adapter.started)


def test_a_missing_gate_log_is_missing_evidence_when_required(tmp_path):
    assert GateLog(tmp_path / "none.csv").overlapping("2026-12-14T01:00:00Z", "2026-12-14T01:00:01Z") == []
    with pytest.raises(FileNotFoundError):
        GateLog(tmp_path / "none.csv", required=True).overlapping("2026-12-14T01:00:00Z", "2026-12-14T01:00:01Z")


def test_each_window_start_keeps_its_own_receipt_and_binds_observations(tmp_path):
    marker, lock = tmp_path / "TIMING-WINDOW", tmp_path / "machine.lock"
    marker.touch()
    stamps = iter(["2026-12-14T01:00:00.000001Z", "2026-12-14T02:00:00.000001Z"])
    adapter = WindowAdapter(
        None,
        Window(marker, lock),
        None,
        {},
        None,
        containers=lambda: [],
        sleep=lambda s: None,
        now=lambda: next(stamps),
        starts=tmp_path / "starts",
        method={"files": {"e": "1"}},
    )
    with lock.open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        first = adapter.window_readiness_and_wait()
        second = adapter.window_readiness_and_wait()
    files = sorted((tmp_path / "starts").iterdir())
    assert len(files) == 2 and first["start_id"] != second["start_id"] == adapter.start_id
    assert json.loads(files[0].read_text())["start"] == "2026-12-14T01:00:00.000001Z"


def test_a_learned_mask_excuses_only_the_request_it_was_learned_on():
    reference = {"t": record("t", date="1", target="/x")}
    control = {"t": record("t", outcome="skipped", checks=(), status=500)}
    mask = Preservation.learn([record("t", date="2"), record("t", date="3")])
    rule = Preservation(reference, control, frozenset({"t"}), {"t": mask})
    triggering, logged = rule.split({"t": record("t", date="4", target="/x")})
    assert {d["test"] for d in triggering} == {"t"} and logged == []


def test_a_learned_mask_keeps_the_status_it_was_learned_on():
    reference = {"t": record("t", date="1", status=404)}
    control = {"t": record("t", outcome="skipped", checks=(), status=500)}
    mask = Preservation.learn([record("t", date="2"), record("t", date="3")])
    assert mask == {(0, "header", "date"): ("GET", "/", 200)}
    rule = Preservation(reference, control, frozenset({"t"}), {"t": mask})
    triggering, logged = rule.split({"t": record("t", date="4", status=404)})
    assert {d["test"] for d in triggering} == {"t"}
    entry = rule.listed_log({"t": record("t", date="4", status=200)})[0]
    assert entry["applied"] == [["0", "header", "date", "GET", "/", "200"]]


def test_failed_steps_and_a_failed_gate_end_leave_evidence(tmp_path):
    class Failing:
        def prepare(self, suite, arm, workdir):
            raise TimeoutError("not ready")

        def evidence(self):
            return [{"folder": "prep-1", "polls": [{"at": 0.0, "result": "URLError"}]}]

    log = tmp_path / "LOG.csv"
    log.write_text("start_utc,end_utc,job\n2026-12-14T01:00:01Z,2026-12-14T01:00:01Z,other\n")
    adapter = WindowAdapter(
        Failing(), None, GateLog(log), {}, None, containers=lambda: [], now=lambda: "2026-12-14T01:00:02.0Z"
    )
    attempt = tmp_path / "a.d"
    with pytest.raises(TimeoutError):
        adapter.prepare("s", "full", attempt)
    kept = json.loads((attempt / "failure-evidence.json").read_text())
    assert kept[0]["step"] == "prepare" and kept[0]["evidence"][0]["polls"][0]["result"] == "URLError"
    adapter.started = "2026-12-14T01:00:00.0Z"
    with pytest.raises(RuntimeError):
        adapter.gate_end(adapter.started)
    gate = json.loads((attempt / "gate-end.json").read_text())
    assert gate["end"] == "2026-12-14T01:00:02.0Z" and gate["rows"][0]["job"] == "other"


def test_the_journal_of_each_attempt_is_checked_at_its_end(tmp_path):
    from lesstests.share_window import DockerJournal

    def join(stamp, name):
        return json.dumps({"MESSAGE": f'time="{stamp}" level=info msg="sbJoin: x" eid=1 ep={name} net=bridge'})

    lines = {"own": [join("2026-12-14T01:00:00.5Z", "lesstests-vampi")]}

    def capture(path, start, end):
        path.write_text("\n".join(lines["own"]))
        return DockerJournal(path)

    adapter = WindowAdapter(
        None,
        None,
        GateLog(tmp_path / "none.csv"),
        {},
        None,
        containers=lambda: [],
        now=lambda: "2026-12-14T01:00:02.0Z",
        journal=capture,
        own=frozenset({"lesstests-vampi"}),
    )
    adapter.attempt, adapter.started = tmp_path / "a.d", "2026-12-14T01:00:00.0Z"
    assert adapter.gate_end(adapter.started) == "2026-12-14T01:00:02.0Z"
    lines["own"].append(join("2026-12-14T01:00:01.0Z", "intruder"))
    with pytest.raises(RuntimeError, match="intruder"):
        adapter.gate_end(adapter.started)
    lines["own"] = []
    with pytest.raises(RuntimeError, match="incomplete"):
        adapter.gate_end(adapter.started)


def test_every_arm_of_a_suite_keeps_one_identity_across_attempts_and_resumes(tmp_path):
    refs = References(write(tmp_path / "f1", [record("t")]), write(tmp_path / "f2", [record("t")]), None)
    one, two = tmp_path / "one.json", tmp_path / "two.json"
    one.write_text('{"trees": []}')
    two.write_text('{"trees": [1]}')
    accepted = {"s": one}
    adapter = WindowAdapter(
        None,
        None,
        GateLog(tmp_path / "none.csv"),
        {"s": refs},
        None,
        containers=lambda: [],
        accepted=accepted.get,
        method={"files": {"e": "1"}},
    )
    arm = {"records": str(write(tmp_path / "arm", [record("t")]))}
    first = adapter.verify_observation("s", "full", arm)
    accepted["s"] = two
    with pytest.raises(RuntimeError, match="identity"):
        adapter.verify_observation("s", "shared", arm)
    receipt = tmp_path / "stage1.s.1.full.drawn.1.json"
    receipt.write_text(json.dumps({"valid": True, "arm": "full", "observation": first}))
    pinned = WindowAdapter.pin_from([receipt])
    assert pinned["s"]["plan"] == References.digest([one])
    resumed = WindowAdapter(
        None,
        None,
        GateLog(tmp_path / "none.csv"),
        {"s": refs},
        None,
        containers=lambda: [],
        accepted=accepted.get,
        method={"files": {"e": "1"}},
        pinned=pinned,
    )
    with pytest.raises(RuntimeError, match="identity"):
        resumed.verify_observation("s", "full", arm)


def test_a_failed_workload_writes_its_evidence_only_after_the_clock(tmp_path):
    class Broken:
        def execute(self, suite, arm):
            raise RuntimeError("transport")

        def evidence(self):
            return []

        def stop(self):
            pass

    adapter = WindowAdapter(
        Broken(),
        None,
        GateLog(tmp_path / "none.csv"),
        {},
        None,
        containers=lambda: [],
        now=lambda: "2026-12-14T01:00:00Z",
    )
    adapter.attempt = tmp_path / "a.d"
    with pytest.raises(RuntimeError):
        adapter.execute("s", "full")
    assert not (adapter.attempt / "failure-evidence.json").exists()
    adapter.stop()
    assert json.loads((adapter.attempt / "failure-evidence.json").read_text())[0]["step"] == "execute"


def test_a_journal_rejection_keeps_its_span_decision_and_gate_end(tmp_path):
    def unreadable(path, start, end):
        raise OSError("journal not readable")

    adapter = WindowAdapter(
        None,
        None,
        GateLog(tmp_path / "none.csv"),
        {},
        None,
        containers=lambda: [],
        now=lambda: "2026-12-14T01:00:02.0Z",
        journal=unreadable,
        own=frozenset({"lesstests-vampi"}),
    )
    adapter.attempt, adapter.started = tmp_path / "a.d", "2026-12-14T01:00:00.0Z"
    with pytest.raises(RuntimeError, match="incomplete"):
        adapter.gate_end(adapter.started)
    decision = json.loads((adapter.attempt / "journal-decision.json").read_text())
    assert decision["span"] == ["2026-12-14T01:00:00.0Z", "2026-12-14T01:00:02.0Z"]
    assert decision["capture"].startswith("OSError") and decision["decision"] == "incomplete"
    assert json.loads((adapter.attempt / "gate-end.json").read_text())["end"] == "2026-12-14T01:00:02.0Z"


def test_the_accepted_build_pins_the_identity_before_the_first_arm(tmp_path):
    refs = References(write(tmp_path / "f1", [record("t")]), write(tmp_path / "f2", [record("t")]), None)
    forest = tmp_path / "forest.json"
    forest.write_text('{"trees": []}')
    calls = []

    class Runner:
        def prepare(self, suite, arm, workdir):
            calls.append(arm)

    def adapter(method, pinned=None):
        return WindowAdapter(
            Runner(),
            None,
            GateLog(tmp_path / "none.csv"),
            {"s": refs},
            None,
            containers=lambda: [],
            accepted={"s": forest}.get,
            method=method,
            pinned=pinned or {},
        )

    first = adapter({"files": {"e": "1"}})
    other = tmp_path / "other.json"
    other.write_text('{"trees": [1]}')
    first.verify_observation("s", "build", {"forest": str(other)})
    build = first.verify_observation("s", "build", {"forest": str(forest)})
    assert first.pinned["s"]["plan"] == References.digest([forest])
    receipt = tmp_path / "stage1.s.0.build.construction.1.json"
    receipt.write_text(json.dumps({"valid": True, "arm": "build", "observation": build}))
    pinned = WindowAdapter.pin_from([receipt])
    with pytest.raises(RuntimeError, match="identity"):
        adapter({"files": {"e": "2"}}, pinned).prepare("s", "full", tmp_path / "a.d")
    assert calls == []
    adapter({"files": {"e": "1"}}, pinned).prepare("s", "full", tmp_path / "b.d")
    assert calls == ["full"]
    bare = {k: v for k, v in build.items() if k != "method_identity"}
    receipt.write_text(json.dumps({"valid": True, "arm": "build", "observation": bare}))
    with pytest.raises(ValueError, match="identity"):
        WindowAdapter.pin_from([receipt])


def test_the_reservation_record_must_match_the_live_holder(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    from lesstests.share_window import Reservation

    lock = tmp_path / "machine.lock"
    record = tmp_path / "reservation.json"
    with lock.open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        fake = Reservation.describe("r-1", "e2a", "stage1", os.getpid(), lock, "2026-12-14T01:00:00Z")
        record.write_text(json.dumps(fake))
        with pytest.raises(RuntimeError, match="reservation_id"):
            Reservation(record, "e2a", "stage1").verify()
        monkeypatch.setenv("WINDOW_RESERVATION_ID", "r-1")
        checked = Reservation(record, "e2a", "stage1").verify(lock=lock, reservation_id="r-1")
        assert checked["reservation_id"] == "r-1" and checked["holder_pid"] == os.getpid()
        with pytest.raises(RuntimeError, match="started under"):
            Reservation(record, "e2a", "stage1").verify(lock=lock, reservation_id="r-0")

        # A record that names and holds another lock than the window's machine lock fails (the checker's fixture).
        other = tmp_path / "other.lock"
        with other.open("a") as second:
            fcntl.flock(second, fcntl.LOCK_EX)
            record.write_text(json.dumps(Reservation.describe("r-1", "e2a", "stage1", os.getpid(), other, "x")))
            Reservation(record, "e2a", "stage1").verify()
            with pytest.raises(RuntimeError, match="machine lock"):
                Reservation(record, "e2a", "stage1").verify(lock=lock)

        # A sibling of the recorded stage child cannot join the reservation.
        sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
        try:
            started = Reservation.started(sibling.pid)
            record.write_text(json.dumps({**fake, "stage_pid": sibling.pid, "stage_start": started}))
            with pytest.raises(RuntimeError, match="stage child"):
                Reservation(record, "e2a", "stage1").verify(lock=lock)
        finally:
            sibling.kill()
            sibling.wait()
        record.write_text(json.dumps(fake))
        with pytest.raises(RuntimeError, match="stage"):
            Reservation(record, "e2a", "stage2").verify()
        record.write_text(json.dumps({**fake, "lock_inode": fake["lock_inode"] + 1}))
        with pytest.raises(RuntimeError, match="lock"):
            Reservation(record, "e2a", "stage1").verify()
        record.write_text(json.dumps({**fake, "released_utc": "2026-12-14T02:00:00Z"}))
        with pytest.raises(RuntimeError, match="released"):
            Reservation(record, "e2a", "stage1").verify()
    record.write_text(json.dumps(fake))
    with pytest.raises(RuntimeError, match="does not hold"):
        Reservation(record, "e2a", "stage1").verify()
    with pytest.raises(RuntimeError, match="missing"):
        Reservation(tmp_path / "none.json", "e2a", "stage1").verify()


def test_the_adapter_fails_closed_without_a_matching_reservation(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("WINDOW_RESERVATION_ID", "r-2")

    from lesstests.share_window import MethodIdentity, Reservation

    class Runner:
        def prepare(self, suite, arm, workdir):
            pass

    lock, record = tmp_path / "machine.lock", tmp_path / "reservation.json"
    adapter = WindowAdapter(
        Runner(),
        None,
        GateLog(tmp_path / "none.csv"),
        {},
        None,
        containers=lambda: [],
        now=lambda: "2026-12-14T01:00:00Z",
        reservation=Reservation(record, "e2a", "stage1"),
    )
    with pytest.raises(RuntimeError, match="missing"):
        adapter.prepare("s", "build", tmp_path / "a.d")
    assert json.loads((tmp_path / "a.d/failure-evidence.json").read_text())[0]["step"] == "prepare"
    with lock.open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        fake = Reservation.describe("r-2", "e2a", "stage1", os.getpid(), lock, "x")
        record.write_text(json.dumps({**fake, "method_identity": MethodIdentity.digest(adapter.method)}))
        adapter.prepare("s", "build", tmp_path / "b.d")
        assert adapter.held["reservation_id"] == "r-2"
        record.write_text(json.dumps({**fake, "method_identity": "another"}))
        with pytest.raises(RuntimeError, match="method"):
            adapter.prepare("s", "build", tmp_path / "c.d")


def test_the_method_digest_is_canonical_and_the_reservation_must_name_it(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv("WINDOW_RESERVATION_ID", "r-3")

    from lesstests.share_window import MethodIdentity, Reservation

    one = {"files": {"b": "2", "a": "1"}, "tool_commit": "c", "tool_dirty": False}
    two = {"tool_dirty": False, "tool_commit": "c", "files": {"a": "1", "b": "2"}}
    assert MethodIdentity.digest(one) == MethodIdentity.digest(two)
    assert MethodIdentity.digest(one) != MethodIdentity.digest({**one, "files": {"a": "1", "b": "3"}})
    lock, record = tmp_path / "machine.lock", tmp_path / "reservation.json"
    with lock.open("a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        fake = Reservation.describe("r-3", "e2a", "stage1", os.getpid(), lock, "x")
        record.write_text(json.dumps({**fake, "method_identity": MethodIdentity.digest(one)}))
        Reservation(record, "e2a", "stage1").verify(MethodIdentity.digest(two))
        with pytest.raises(RuntimeError, match="method"):
            Reservation(record, "e2a", "stage1").verify(MethodIdentity.digest({**one, "tool_dirty": True}))


def test_each_check_hashes_the_method_files_again_and_keeps_a_terminal_sidecar(tmp_path):
    from lesstests.share_window import MethodIdentity

    class Runner:
        def prepare(self, suite, arm, workdir):
            pass

    erratum = tmp_path / "ERRATA-TIMING.md"
    erratum.write_text("frozen")
    identity = MethodIdentity((erratum,), tmp_path)
    adapter = WindowAdapter(
        Runner(),
        None,
        GateLog(tmp_path / "none.csv"),
        {},
        None,
        containers=lambda: [],
        now=lambda: "2026-12-14T01:00:00Z",
        method=identity.capture(),
        identity=identity,
        starts=tmp_path / "starts",
    )
    adapter.gate_start()
    adapter.prepare("s", "build", tmp_path / "a.d")
    adapter.gate_end("2026-12-14T01:00:00Z")
    kept = json.loads((tmp_path / "a.d/reservation-terminal.json").read_text())
    assert [c["step"] for c in kept["checks"]] == ["before_arm", "gate_end"] and all(c["ok"] for c in kept["checks"])

    # A file that changes after the pin stops the next arm, and the failed check is kept on that outcome too.
    erratum.write_text("changed")
    adapter.gate_start()
    with pytest.raises(RuntimeError, match="changed since"):
        adapter.prepare("s", "build", tmp_path / "b.d")
    with pytest.raises(RuntimeError, match="changed since"):
        adapter.gate_end("2026-12-14T01:00:01Z")
    kept = json.loads((tmp_path / "b.d/reservation-terminal.json").read_text())
    assert not any(c["ok"] for c in kept["checks"])

    # A failure before preparation still leaves a sidecar, linked by the gate start, with no attempt folder.
    adapter.gate_start()
    with pytest.raises(RuntimeError):
        adapter.gate_end("2026-12-14T01:00:02Z")
    sidecar = json.loads((tmp_path / "starts/attempt-reservations/2026-12-14T010000Z.json").read_text())
    assert sidecar["attempt"] is None and sidecar["checks"][0]["step"] == "gate_end"

    # A dirty tool checkout is refused, since its digest cannot say which bytes ran.
    erratum.write_text("frozen")

    class Dirty:
        def capture(self):
            return {**identity.capture(), "tool_dirty": True}

    adapter.identity = Dirty()
    with pytest.raises(RuntimeError, match="not committed"):
        adapter.hold("window_start")


def test_a_failing_inventory_or_teardown_still_leaves_the_terminal_sidecar(tmp_path):
    class Runner:
        def stop(self):
            raise OSError("teardown failed")

    adapter = WindowAdapter(
        Runner(), None, GateLog(tmp_path / "none.csv"), {}, None, containers=lambda: ["intruder"], starts=tmp_path
    )
    begin = adapter.gate_start()
    with pytest.raises(RuntimeError, match="Containers up"):
        adapter.no_other_container()
    sidecar = tmp_path / "attempt-reservations" / f"{begin.replace(':', '')}.json"
    assert json.loads(sidecar.read_text())["ended_by"] == "inventory"
    with pytest.raises(OSError):
        adapter.stop()
    kept = json.loads(sidecar.read_text())
    assert kept["ended_by"] == "stop" and [c["step"] for c in kept["checks"]] == ["inventory", "stop"]


@pytest.mark.parametrize(
    "broken",
    ["inventory_raises", "inventory_foreign", "stop_raises", "evidence_raises", "gate_log_raises", "interrupt"],
)
def test_every_step_around_the_inventory_leaves_one_terminal_sidecar(tmp_path, broken):
    class Runner:
        def prepare(self, suite, arm, workdir):
            pass

        def stop(self):
            if broken == "stop_raises":
                raise OSError("teardown failed")
            if broken == "interrupt":
                raise KeyboardInterrupt

        def evidence(self):
            if broken == "evidence_raises":
                raise ValueError("evidence unreadable")
            return {}

    def containers():
        if broken == "inventory_raises":
            raise subprocess.CalledProcessError(1, ["docker", "ps"])
        return ["intruder"] if broken == "inventory_foreign" else []

    class Gate:
        def overlapping(self, start, end):
            if broken == "gate_log_raises":
                raise OSError("gate log unreadable")
            return []

    adapter = WindowAdapter(Runner(), None, Gate(), {}, None, containers=containers, starts=tmp_path)
    begin = adapter.gate_start()
    sidecar = tmp_path / "attempt-reservations" / f"{begin.replace(':', '')}.json"
    assert json.loads(sidecar.read_text())["ended_by"] == "open"
    adapter.prepare("s", "full", tmp_path / "a.d")
    if broken == "evidence_raises":
        adapter.deferred.append(("execute", RuntimeError("workload failed")))

    # The stage's cleanup block: teardown, inventory, gate end, cut short at the first step that raises.
    with pytest.raises((Exception, KeyboardInterrupt)):  # noqa: B017, PT011
        adapter.stop()
        adapter.no_other_container()
        adapter.gate_end(begin)
    kept = json.loads(sidecar.read_text())
    assert kept["ended_by"] in {"stop", "inventory", "gate_end"} and not kept["checks"][-1]["ok"], kept
    assert len(list((tmp_path / "attempt-reservations").glob("*.json"))) == 1


def test_a_failing_clock_read_never_rewrites_the_last_attempts_sidecar(tmp_path):
    stamps = iter(["2026-12-14T01:00:00Z"])

    def now():
        return next(stamps)

    class Runner:
        def stop(self):
            raise OSError("teardown failed")

    adapter = WindowAdapter(Runner(), None, GateLog(tmp_path / "none.csv"), {}, None, now=now, starts=tmp_path)
    adapter.gate_start()
    first = (tmp_path / "attempt-reservations/2026-12-14T010000Z.json").read_text()
    with pytest.raises(StopIteration):
        adapter.gate_start()
    with pytest.raises(OSError):
        adapter.stop()
    assert (tmp_path / "attempt-reservations/2026-12-14T010000Z.json").read_text() == first
