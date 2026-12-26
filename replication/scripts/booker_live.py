"""Record and recheck the package's local Booker regression suite."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import rescore
from tool_source import ToolSource

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "suites/booker_single"
IMAGE = "mwinteringham/restfulbooker@sha256:a87ae093264caf64cad2557256921cbdb1fec466d6356b5e140e3f060b904f04"


def guard(directory):
    """Check the available space for recording.

    Raises:
        SystemExit: If less than four GiB is available.
    """
    if shutil.disk_usage(directory).free < 4 * 1024**3:
        raise SystemExit("Available disk is below four GiB")


def load(path):
    """Read a JSON record.

    Returns:
        The decoded record.
    """
    return json.loads(path.read_text())


def record(output, pick=None):
    """Record the full Booker suite or a selected subset.

    Raises:
        FileExistsError: If the arm output already exists.
    """
    from lesstests.record.proxy import Address
    from lesstests.record.recording import Recorder, Recording
    from lesstests.subject.service import ContainerSpec
    from lesstests.subject.subjects import LocalSubject, Runners

    if output.exists():
        raise FileExistsError(output)
    start = time.monotonic()
    recording = Recording(output)
    subject = LocalSubject(
        "restful-booker",
        ContainerSpec(image=IMAGE, port=3001, health_path="/booking"),
        Address("127.0.0.1", 3001),
        3002,
        "api.json",
    )
    toolchain = subject.toolchain
    built = toolchain.project(PROJECT, recording.project_folder, ())
    built.prepare()
    connection = subject.connect({})
    suite = toolchain.suite(built, "generations", connection.settings)
    runner = Runners.of(subject, built, output / "testng", connection.settings)
    tests = suite.tests()
    assert len(tests) == 34
    if pick is not None:
        tests = [t for t in tests if t.id in pick]
        assert {t.id for t in tests} == set(pick)
    recorder = Recorder(
        suite,
        runner,
        connection.service,
        connection.proxy,
        recording,
        subject.reset_policy,
        connection.code,
        0,
        output / "attempts.jsonl",
    )
    recorder.run(
        {"subject": subject.name, "suite": "single", "image": IMAGE, "spec": str(rescore.description_path("booker"))},
        tests=tests,
    )
    retained = records(output)
    events = [json.loads(row) for row in (output / "attempts.jsonl").read_text().splitlines()]
    issues = {
        "timeouts": sum(bool(r["timeout"]) for r in events),
        "proxy_errors": sum(len(r["errors"]) for r in events),
        "connection_errors": sum(
            any(
                s in f.read_text(errors="replace")
                for s in ("java.net.ConnectException", "java.net.SocketException", "java.net.SocketTimeoutException")
            )
            for f in (output / "testng").glob("*/console.log")
        ),
    }
    assert set(retained) == {t.id for t in tests} and load(output / "meta.json").get("finished")
    assert len(events) == len(tests) and sum(r["reset"] for r in events) == len(tests)
    assert all(r["outcome"] in {"passed", "failed"} and not r["errors"] for r in retained.values())
    elapsed = time.monotonic() - start
    print(output.name, len(tests), "tests", len(events), "attempts", f"{elapsed:.2f} wall seconds", issues, flush=True)
    assert not any(issues.values()), issues
    (output / "run_summary.json").write_text(json.dumps({"seconds": elapsed, "issues": issues}) + "\n")


def records(output):
    """Read per test recordings from an arm.

    Returns:
        The recordings keyed by test identifier.
    """
    return {f.stem: load(f) for f in sorted((output / "tests").glob("*.json"))}


def scored(output, spec, modules, scratch):
    """Measure coverage for the recordings of an arm.

    Returns:
        The coverage items by test identifier.
    """
    return {key: rescore.items(record, spec, None, scratch, modules) for key, record in records(output).items()}


def run_arm(work, pick=None):
    """Run one recording arm in a fresh process.

    Returns:
        The recorded wall time.

    """
    command = [sys.executable, str(Path(__file__).resolve()), "record", str(work)]
    if pick is not None:
        command.append(str(pick))
    subprocess.run(command, check=True)
    return load(work / "run_summary.json")["seconds"]


def main():
    """Check the recipe inputs or run the full and reduced Booker arms.

    Raises:
        SystemExit: If usage, Java setup or the live comparison fails.
        FileExistsError: If the run output already exists.
    """
    if len(sys.argv) == 2 and sys.argv[1] == "check_recorder":
        sys.path.insert(0, str(ToolSource.load(ToolSource.RECORDER)))
        from lesstests.record.recording import Recorder
        from lesstests.subject.subjects import LocalSubject

        assert Recorder and LocalSubject and (PROJECT / "pom.xml").is_file()
        print("Booker recorder imports and Java project path checked")
        return
    if len(sys.argv) == 3 and sys.argv[1] == "check":
        subprocess.run([sys.executable, __file__, "check_recorder"], check=True)
        rescore.description_path("booker")
        rescore.checked_imports(Path(sys.argv[2]))
        from lesstests.select.selection import SmallestCover

        assert SmallestCover
        print("Booker scoring imports and external input paths checked")
        return
    if len(sys.argv) in (3, 4) and sys.argv[1] == "record":
        sys.path.insert(0, str(ToolSource.load(ToolSource.RECORDER)))
        output = Path(sys.argv[2])
        guard(output.parent)
        pick = Path(sys.argv[3]).read_text().splitlines() if len(sys.argv) == 4 else None
        record(output, pick)
        return
    if len(sys.argv) != 3:
        raise SystemExit("Use python scripts/booker_live.py SCRATCH RESTCOV_SCRIPT")
    work, restcov = map(Path, sys.argv[1:])
    guard(work.parent)
    if work.exists():
        raise FileExistsError(work)
    if not os.environ.get("JAVA_HOME"):
        raise SystemExit("Set JAVA_HOME to Java 21")
    os.environ["PATH"] = str(Path(os.environ["JAVA_HOME"]) / "bin") + os.pathsep + os.environ["PATH"]
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    subprocess.run(["docker", "image", "inspect", IMAGE], stdout=subprocess.DEVNULL, check=True)
    spec = rescore.description_path("booker")
    modules = rescore.checked_imports(restcov)
    from lesstests.coverage.restcov import CoverageSet
    from lesstests.select.selection import SmallestCover
    from lesstests.subject.java import JavaTest

    work.mkdir(parents=True)
    scratch = work / "measure"
    scratch.mkdir()
    full = work / "full"
    small = work / "regression"
    full_time = run_arm(full)
    guard(work)
    measured = scored(full, spec, modules, scratch)
    raw = records(full)
    sets = {JavaTest.from_id(t): CoverageSet.from_list(sorted(items)) for t, items in measured.items()}
    cost = {key: len(raw[key.id]["exchanges"]) for key in sets}
    target = CoverageSet.union(sets.values())
    selected = SmallestCover().select(sets, cost, target)
    pick = [t.id for t in selected]
    print("Reduce kept", len(pick), "tests and", sum(cost[t] for t in selected), "recorded requests", flush=True)
    (work / "pick.txt").write_text("\n".join(pick) + "\n")
    guard(work)
    reduced_time = run_arm(small, work / "pick.txt")
    smaller = scored(small, spec, modules, scratch)
    observed = set().union(*smaller.values())
    expected = set().union(*measured.values())
    after = records(small)
    matched = sum(after[k]["outcome"] == raw[k]["outcome"] for k in pick)
    summary = {
        "full_tests": len(raw),
        "regression_tests": len(after),
        "full_items": len(expected),
        "regression_items": len(observed),
        "missing_items": len(expected.difference(observed)),
        "new_items": len(observed.difference(expected)),
        "matching_verdicts": matched,
        "full_seconds": full_time,
        "regression_seconds": reduced_time,
    }
    print(json.dumps(summary, sort_keys=True), flush=True)
    (work / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if expected != observed or matched != len(pick):
        raise SystemExit("The live regression differs from its full control")


if __name__ == "__main__":
    main()
