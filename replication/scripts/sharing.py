"""Recount the recorded Share and Boundary results."""

import csv
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

import rescore

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


D = chr(45)
ROOT = Path(__file__).resolve().parents[1]


def read(path):
    """Read one JSON record or ledger.

    Returns:
        The decoded data.
    """
    return json.loads(path.read_text())


def calculate_local(data, measurements):
    """Recount the local Share plan and VAmPI totals."""
    plans = [row for row in data["plans"] if row["rename"] == "True" and row["barrier"] == "False"]
    totals = [sum(row[key] for row in plans) for key in ("tests", "requests", "refills", "cached_refills")]
    assert totals == [671, 909, 212, 54]
    print("Share plans for", totals[0], "tests and", totals[1], "requests with", totals[2], "refills")
    counts = Counter()
    for row in data["expanded"]:
        counts[row["rule"], row["terminal"]] += row["hits"]
    print(
        "Built and expanded earlier reuse",
        counts["built", "False"],
        counts["expanded", "False"],
        "expanded including final",
        counts["expanded", "True"],
    )
    assert [counts["built", "False"], counts["expanded", "False"], counts["expanded", "True"]] == [54, 56, 196]
    for r in data["final"]:
        suite, matches = r["suite"], [a for a in data["matches"] if a["suite"] == r["suite"]]
        for field in ("frozen", "grouped", "outcome_control", "outcome_final_one", "outcome_final_two"):
            assert r[field] == sum(a[field] for a in matches)
        arms = {a["arm"]: a for a in measurements if a["suite"].lower() == suite and a["kind"] == "VAmPI"}
        assert arms["final physical"]["exchanges"] == r["forwarded"]
        assert arms["final"]["exchanges"] == r["observed"]
        catalog = {tuple(v) for arm in ("full1", "full2") for v in arms[arm]["items"]}
        assert catalog == set(map(tuple, arms["final"]["items"]))
        print(
            suite,
            r["forwarded"],
            "requests",
            r["resets"],
            "resets",
            len(catalog),
            "items",
            r["frozen"],
            "matching tests",
        )


def todo_sets(arm):
    """Extract the four coverage sets for a Todo arm.

    Returns:
        Coverage sets keyed by criterion.
    """
    exchanges = [e for u in arm["units"].values() for e in u["exchanges"] if e["served"] == "live"] + arm["stray"]
    paths = {e["route"] for e in exchanges}
    ops = {(e["method"], e["route"]) for e in exchanges}
    statuses = {(e["method"], e["route"], e["status"]) for e in exchanges}
    return {
        "paths": paths,
        "operations": ops,
        "status classes": {(m, p, s // 100) for m, p, s in statuses},
        "statuses": statuses,
    }


def calculate_todo(data, location):
    """Recount Todo coverage and replay costs from saved arms."""
    totals = Counter()
    coverage = Counter()
    for name, result in data.items():
        records = read(location / name)
        base = todo_sets(records["original"])
        assert {k: len(v) for k, v in base.items()} == result["original"]
        coverage.update(result["original"])
        for arm, record in records.items():
            units = list(record["units"].values())
            live = sum(e["served"] == "live" for u in units for e in u["exchanges"])
            cached = sum(e["served"] != "live" for u in units for e in u["exchanges"])
            stray = len(record["stray"])
            expected = result["costs"][arm]
            assert (len(units), sum(u["passed"] for u in units), live, cached, stray, record["resets"]) == tuple(
                expected[k] for k in ("files", "passed", "live", "cached", "stray", "resets")
            )
            totals[arm, "requests"] += live + stray
            totals[arm, "resets"] += record["resets"] + 1
            if arm in ("exact", "share"):
                after = todo_sets(record)
                assert {k: [len(v & base[k]), len(base[k]), len(v - base[k])] for k, v in after.items()} == result[arm]
    assert [totals[arm, field] for arm in ("original", "share", "exact") for field in ("requests", "resets")] == [
        685,
        165,
        471,
        89,
        671,
        158,
    ]
    print("Todo original, Share and exact")
    for arm in ("original", "share", "exact"):
        print(arm, totals[arm, "requests"], "requests", totals[arm, "resets"], "resets")
    print("Todo coverage bases", dict(coverage))


def calculate_boundary(data, expected, measurements):
    """Check and write the saved Boundary and Random comparisons."""
    records = {
        (row["suite"].lower().replace(D, " ").replace("restful ", "").replace(" agent", ""), row["arm"]): row
        for row in expected
    }
    by_case = {(r["suite"], r["arm"]): r["items"] for r in measurements if r["kind"] == "Boundary"}
    table = []
    totals = Counter()
    for suite, record in data.items():
        full, kept = [set(map(tuple, record[k])) for k in ("full", "kept")]
        lost = full.difference(kept)
        observed = {}
        for arm, r in record["arms"].items():
            after = set(map(tuple, r["after"]))
            assert after == set(map(tuple, by_case[suite, arm]))
            recovered, given = len(lost & after), len(kept.difference(after))
            saved = records[suite.lower(), arm]
            assert (record["tests"], len(lost), recovered, given, r["added_requests"]) == tuple(
                saved[k] for k in ("tests", "lost_items", "recovered_items", "given_up_items", "requests_added")
            )
            observed[arm] = recovered, given
        rounds = [observed["random" + D + str(i)] for i in range(1, 7)]
        rec, give = observed["boundary"]
        totals.update(tests=record["tests"], lost=len(lost), recovered=rec, given=give)
        random_give = [v for _, v in rounds[:5]]
        table.append(
            [
                suite,
                record["tests"],
                len(lost),
                rec,
                give,
                ", ".join(str(v) for v, _ in rounds[:5]),
                rounds[5][0],
                min(random_give),
                max(random_give),
            ]
        )
    assert dict(totals) == {"tests": 71, "lost": 27, "recovered": 1, "given": 24}
    display_order = {
        s: i
        for i, s in enumerate(
            ("PetStore single", "Booker single", "PetStore EvoMaster", "Booker EvoMaster", "VAmPI EvoMaster")
        )
    }
    table.sort(key=lambda row: display_order[row[0]])
    table.append(["All five", totals["tests"], totals["lost"], totals["recovered"], totals["given"], "", "", "", ""])
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    with (out / "table5.csv").open("w", newline="") as stream:
        csv.writer(stream).writerows(
            [
                [
                    "Suite",
                    "Tests",
                    "Lost",
                    "Boundary recovered",
                    "Boundary given up",
                    "Random recovered",
                    "Draw six recovered",
                    "Random given up minimum",
                    "Random given up maximum",
                ],
                *table,
            ]
        )
    print("Table V matches all five suites and six draws")
    print("Boundary totals", dict(totals))


def main():
    """Rescore the saved arms and recount the sharing results.

    Raises:
        SystemExit: If the required command arguments are missing.
    """
    if len(sys.argv) != 3:
        raise SystemExit("Use python scripts/sharing.py SHARE_ARCHIVE RESTCOV_SCRIPT")
    archive, tool = map(Path, sys.argv[1:])
    modules = rescore.checked_imports(tool)
    data = ROOT / "data/sharing"
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work)
        rescore.unpack_json(archive, scratch)
        measures = read(scratch / "measurements.json")
        for r in measures:
            units = read(scratch / r["file"])
            exchanges = [e for unit in units.values() for e in unit["exchanges"]]
            assert len(units) == r["tests"] and len(exchanges) == r["exchanges"]
            spec = rescore.description_path(r["api"].split("_", 1)[0])
            actual = rescore.items({"exchanges": exchanges}, spec, r["base"], scratch, modules)
            assert actual == set(map(tuple, r["items"])), (r["kind"], r["suite"], r["arm"])
        print(len(measures), "masked VAmPI and Boundary item sets match")
        calculate_local(read(data / "local_share.json"), measures)
        calculate_todo(read(data / "todo.json"), scratch)
        calculate_boundary(read(data / "boundary.json"), read(data / "boundary_expected.json"), measures)


if __name__ == "__main__":
    main()
