"""Recount the additional tables from masked audit evidence."""

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import ceil, isclose
from pathlib import Path
from statistics import median

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/audit"
OUT = ROOT / "out"


def read(name):
    """Read an audit ledger from the data directory.

    Returns:
        The decoded ledger.
    """
    return json.loads((DATA / f"{name}.json").read_text())


def put(name, header, rows):
    """Write a table and its header to the output folder."""
    OUT.mkdir(exist_ok=True)
    with (OUT / f"{name}.csv").open("w", newline="") as stream:
        csv.writer(stream).writerows([header, *rows])


def check_rows(actual, expected):
    """Check every computed row against its printed reference.

    Raises:
        ValueError: If a row or row count differs.
    """
    if actual != expected:
        for row, printed in zip(actual, expected, strict=False):
            if row != printed:
                raise ValueError(f"Computed {row}. Paper prints {printed}.")
        raise ValueError(f"Computed {len(actual)} rows. Paper prints {len(expected)}.")


def scope():
    """Recount the nine local suite sizes from Java test annotations."""
    data = read("scope")
    catalog = json.loads((ROOT / "suites/catalog.json").read_text())
    roster = {Path(row["project"]).name: row["tests"] for row in catalog.values()}
    rows = []
    checked = 0
    for api in data["scope"]:
        for project, expected in zip(api["projects"], api["tests"], strict=False):
            java = (ROOT / "suites" / project / "src/test/java").rglob("*.java")
            tests = sum(len(re.findall(r"^\s*@Test\b", f.read_text(), re.MULTILINE)) for f in java)
            assert tests == roster[project] == expected, project
            checked += 1
        rows.append([api["service"], api["operations"], *api["tests"], *api["results"]])
    assert checked == len(catalog) == 9
    put("table1", ["API", "Operations", "Single", "Multi", "EvoMaster", "RQ1", "RQ2", "RQ3"], rows)
    put("table1_added", ["Added system", "Suite", "Supplies"], data["added"])
    print(f"Table I prints {len(rows)} scope rows and {len(data['added'])} added system rows")
    print(f"Verified {checked} local suite sizes from Java annotations and the catalogue")


def interval(clock):
    """Compute the elapsed time between two clock readings.

    Returns:
        The closing reading minus the opening reading.
    """
    open_at, close_at = clock
    assert close_at > open_at
    return close_at - open_at


def limits(values):
    """Find the endpoints of a sample.

    Returns:
        The minimum and maximum.
    """
    return min(values), max(values)


def vampi():
    """Recount the VAmPI sharing timings and outcome summaries."""
    data = read("vampi_timing")
    receipts = data["receipts"]
    phases = Counter(row["phase"] for row in receipts)
    assert phases == {"construction": 2, "drawn": 20, "preservation": 20}
    assert all(r["valid"] and r["load"] < 1 and not r["mismatches"] for r in receipts)
    rows = []
    for name in ("Single agent", "Multi agent"):
        suite = data["suites"][name]
        attempts = [r for r in receipts if r["suite"] == name]
        (build,) = [r for r in attempts if r["phase"] == "construction"]
        saving_seconds = []
        saving_percent = []
        times = defaultdict(list)
        skipped = Counter()
        grouped = Counter()
        for rnd in range(1, 6):
            selected = {r["arm"]: r for r in attempts if r["round"] == rnd and r["phase"] == "drawn" and r["selected"]}
            assert set(selected) == {"full", "shared"}
            full, shared = (selected[arm] for arm in ("full", "shared"))
            for r in (full, shared):
                assert sum(r["outcomes"].values()) == suite["tests"]
                times[r["arm"]].append(interval(r["clock"]))
                skipped[r["arm"]] += r["outcomes"].get("skipped", 0)
                grouped[r["arm"]] += r["differed"][0]
                assert r["refills"] == (0 if r["arm"] == "full" else (36 if name == "Single agent" else 14))
            difference = times["full"][-1] - times["shared"][-1]
            percent = 100 * difference / times["full"][-1]
            assert difference > 0
            saving_seconds.append(difference)
            saving_percent.append(percent)
            outcomes = [f"{r['outcomes'].get('skipped', 0)}, {r['outcomes'].get('failed', 0)}" for r in (full, shared)]
            matches = [", ".join(map(str, r["differed"])) for r in (full, shared)]
            rows.append(
                [
                    str(rnd),
                    f"{times['full'][-1]:.1f}",
                    f"{times['shared'][-1]:.1f}",
                    f"{difference:.1f}",
                    f"{percent:.1f}",
                    *outcomes,
                    *matches,
                ]
            )
        full_median, shared_median = (median(times[arm]) for arm in ("full", "shared"))
        payback = interval(build["clock"]) / (full_median - shared_median)
        confirmations = [a for a in attempts if a["phase"] == "preservation"]
        assert len(confirmations) == 10 and all(isinstance(a["recurrence"], bool) for a in confirmations)
        print(
            name,
            f"full median {full_median:.1f}, shared median {shared_median:.1f}, "
            f"median paired saving {median(saving_seconds):.1f} seconds and {median(saving_percent):.1f} percent",
        )
        print(
            f"Construction {interval(build['clock']):.2f} seconds, "
            f"payback {payback:.2f} runs ({ceil(payback)} whole runs)"
        )
        print(f"Confirmations recurring {sum(a['recurrence'] for a in confirmations)} of {len(confirmations)}")
        for arm in ("full", "shared"):
            print(
                f"{arm} range {limits(times[arm])}, skips {skipped[arm]} of {5 * suite['tests']}, "
                f"grouped differences {grouped[arm]} of {5 * suite['grouped']}"
            )
    check_rows(rows, data["paper"])
    names = ["Single agent"] * 5 + ["Multi agent"] * 5
    put(
        "table8",
        [
            "Suite",
            "Round",
            "Full seconds",
            "Shared seconds",
            "Saving seconds",
            "Saving percent",
            "Full skipped and failed",
            "Shared skipped and failed",
            "Full differed",
            "Shared differed",
        ],
        [[suite, *row] for suite, row in zip(names, rows, strict=True)],
    )
    print(f"Table VIII matches {len(rows)} printed pairs from {len(receipts)} receipts")


def utc_nanoseconds(stamp):
    """Convert a UTC timestamp to integer nanoseconds.

    Returns:
        Nanoseconds since the Unix epoch.
    """
    whole, _, fraction = stamp.removesuffix("Z").partition(".")
    second = datetime.fromisoformat(whole).replace(tzinfo=timezone.utc)
    return int(second.timestamp()) * 10**9 + int(fraction.ljust(9, "0"))


def todo():
    """Recount the Todo timings and compare the printed seconds."""
    data = read("todo_timing")
    attempts = data["receipts"]
    assert len(attempts) == 100
    (open_row,) = [r for r in attempts if not r["complete"]]
    assert open_row["round"] == 4 and not open_row["started"] and not open_row["valid"]
    selected = {}
    for r in attempts:
        if r is open_row:
            continue
        assert r["valid"] and r["checks"] and all(r["checks"]) and r["load"] < 1
        start, end = [utc_nanoseconds(stamp) for stamp in r["clock"]]
        assert abs((end - start) / 10**9 - r["seconds"]) < 0.5
        key = (r["suite"], r["arm"], r["round"])
        assert key not in selected
        selected[key] = r
    rows = []
    slowdown = []
    arm_seconds = defaultdict(list)
    for suite, *_ in data["paper"]:
        row = [suite]
        for arm in ("full", "share", "exact"):
            a, b, c = [selected[suite, arm, rnd]["seconds"] for rnd in (1, 2, 3)]
            slowdown.append(c / ((a + b) / 2) - 1)
            arm_seconds[arm].extend((a, b, c))
            row.append(", ".join(f"{value:.1f}" for value in (a, b, c)))
        rows.append(row)
    assert len(selected) == 99 and len(data["builds"]) == 11
    builds = data["builds"].values()
    assert all(isclose(r["record"] + r["share"] + r["exact"], r["seconds"], abs_tol=0.01) for r in builds)
    header = ["Suite", "As written in rounds 1 to 3", "Share in rounds 1 to 3", "Exact in rounds 1 to 3"]
    put("table9", header, rows)
    check_rows(rows, data["paper"])
    for arm, observed in arm_seconds.items():
        print(arm, "seconds range", " to ".join(f"{n:.1f}" for n in limits(observed)))
    for tag in ("seconds", "record"):
        print("Build", tag, "range", " to ".join(f"{n:.1f}" for n in limits([r[tag] for r in builds])))
    print(f"Round 3 slowdown median {100 * median(slowdown):.0f} percent, up to {100 * max(slowdown):.0f} percent")
    print(f"Table IX recount: {len(rows)} suites and {len(selected)} timed runs, plus one open receipt")
    print(f"All {len(selected)} printed times match direct rounding.")


def live():
    """Recount recorded agreement, request costs and item losses for live versions."""
    data = read("live")
    rows = []
    compact = defaultdict(dict)
    totals = Counter()
    overlaps = Counter()
    for r in data["versions"]:
        suite, version = r["suite"], r["version"]
        before, after = set(r["archive_items"]), set(r["live_items"])
        nitems = len(after)
        assert before == after
        lost = r["full_items"] - nitems
        assert lost >= 0
        for name, (reference, common, missing, added) in r["coverage"].items():
            assert added == 0 and common == nitems and missing == reference - common
            assert missing == (lost if name.endswith("full") else 0)
        entries = r["entries"]
        agreement = sum(all(e[1:]) for e in entries)
        for unstable, outcome, site, sequence, body in entries:
            assert outcome and site
            agree = sequence and body
            key = "unstable" if unstable else "stable"
            totals[key + "_tests"] += 1
            totals[key + "_agree"] += agree
            overlaps[not sequence, not body] += 1
        totals.update(
            {
                "kept_tests": len(entries),
                "agreement_all": agreement,
                "disagreement": len(entries) - agreement,
                "versions_full_coverage": lost == 0,
                "kept_bug_tests": sum(r["bug_tests"].values()),
                "live_bug_tests": r["bug_tests"].get("same", 0),
            }
        )
        totals.update(r["cost"])
        totals.update(r["gates"])
        cost = r["cost"]
        assert cost["live_requests"] == cost["live_final_exchanges"] + cost["live_test_retries"]
        groups = f"{r['groups'].count('same')}/{len(r['groups'])}"
        rows.append(
            [
                suite,
                version,
                str(len(entries)),
                str(agreement),
                str(nitems),
                str(cost["live_requests"]),
                str(cost["live_resets"]),
                groups,
            ]
        )
        if r["standard"]:
            compact[suite][version] = (f"{agreement}/{len(entries)}", str(lost))
    check_rows(rows, data["paper"]["full"])
    short = []
    for suite, versions in compact.items():
        columns = [versions[v] for v in ("Regression", "75 percent", "50 percent", "25 percent", "Smoke")]
        assert all(loss == "0" for agree, loss in columns[:3])
        short.append([suite, *[agree for agree, loss in columns], *[loss for agree, loss in columns[-2:]]])
    check_rows(short, data["paper"]["compact"])
    for k in totals.keys() & data["totals"].keys():
        assert totals[k] == data["totals"][k], (k, totals[k], data["totals"][k])
    assert len(rows) == 55 and len(short) == 9 and totals["high_gates"] == data["totals"]["high_blocks"]
    assert (overlaps[True, False], overlaps[False, True], overlaps[True, True]) == (54, 43, 12)
    put(
        "table4",
        ["Suite", "Regression agree", "75 agree", "50 agree", "25 agree", "Smoke agree", "25 lost", "Smoke lost"],
        short,
    )
    put("table10", ["Suite", "Version", "Kept", "Agree", "Items", "Requests", "Resets", "Reproduced of held"], rows)
    print(f"Tables IV and X match 45 standard and 55 total versions with {totals['kept_tests']} kept entries")
    print(
        f"All compared fields agree for {totals['agreement_all']} entries. Sequence alone 54, body alone 43, both 12."
    )
    print(
        f"Requests {totals['live_requests']}, final exchanges {totals['live_final_exchanges']}, "
        f"resets {totals['live_resets']}"
    )


def boundary():
    """Recount Boundary control totals and final answer changes."""
    data = read("boundary")
    output = []
    totals = defaultdict(Counter)
    categories = Counter()
    causes = Counter()
    extra = Counter()
    for r in data["cells"]:
        counts = r["counts"]
        assert counts["controls"] == 2 * counts["kept_tests"] and counts["requests_added"] == 0
        for metric, prefix in (("items", "item"), ("values_sent", "value")):
            observed = {k: set(v) for k, v in r["differences"][metric].items()}
            assert observed["recovered"] <= observed["missing"]
            assert not (observed["given_up"] & observed["missing"])
            assert not (observed["beyond"] & (observed["given_up"] | observed["missing"]))
            assert all(len(v) == counts[prefix + "_" + k] for k, v in observed.items())
            assert all(present and absent == 0 for present, absent in r["control_checks"][metric])
        output.append([r["suite"], r["budget"], r["with_random"], *counts.values()])
        scope = "phase 1 and phase 2" if r["with_random"] else "phase 2 only"
        for group in (scope, "all"):
            totals[group].update(counts)
        extra[scope] += bool(counts["item_given_up"])
        categories.update(r["criteria"])
        causes.update(r["causes"])
    assert len(output) == 27 and sum(row[2] for row in output) == 5
    put("boundary27", ["Suite", "Budget", "Random observed", *data["cells"][0]["counts"]], output)
    for group in ("phase 1 and phase 2", "phase 2 only", "all"):
        expected = data["totals"][group]
        observed = totals[group]
        for k in expected.keys() & observed.keys():
            assert expected[k] == observed[k], (group, k, expected[k], observed[k])
        print(
            group,
            "missing, recovered, given up, beyond full",
            [observed[f"item_{k}"] for k in ("missing", "recovered", "given_up", "beyond")],
        )
        print(
            group,
            "wider value missing, recovered, given up",
            [observed[f"value_{k}"] for k in ("missing", "recovered", "given_up")],
        )
    assert extra["phase 2 only"] == 19 and sum(categories.values()) == 144
    assert sum(causes.values()) == 144
    print("Items given up by criterion", dict(categories))
    print("Items given up by reason", dict(causes))
    print("Boundary matches all 27 cells")

    answers = json.loads((ROOT / "data/sharing/boundary_answers.json").read_text())
    # Each final arm row comes before its corresponding single trial row.
    final = answers[::2]
    assert len(final) == 35
    for arm, trial in zip(final, answers[1::2], strict=True):
        assert (arm["suite"], arm["arm"]) == (trial["suite"], trial["arm"])
    edited, status, still_passed = (
        sum(row[key] for row in final) for key in ("accepted", "status_same_verdict", "body_still_passed")
    )
    assert (edited, status, still_passed) == (332, 8, 44)
    assert status == sum(row["status_changed"] for row in final)
    assert not any(row["status_still_passed"] for row in final)
    print(
        f"Final edited arm entries {edited}, status changes with the same verdict {status}, "
        f"body changes while passing {still_passed}"
    )


COMMANDS = {"scope": scope, "vampi": vampi, "todo": todo, "live": live, "boundary": boundary}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        raise SystemExit("Use python scripts/audit.py scope, vampi, todo, live or boundary")
    COMMANDS[sys.argv[1]]()
