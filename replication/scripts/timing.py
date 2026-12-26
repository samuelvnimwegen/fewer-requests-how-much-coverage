"""Recount the recorded stage one timing table."""

import csv
import gzip
import json
import random
from collections import Counter, defaultdict
from math import isclose, log
from pathlib import Path
from statistics import median

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


ROOT = Path(__file__).resolve().parents[1]


def paired_test(pairs, expected):
    """Repeat the paired sign swap comparison."""
    suites = sorted(pairs)
    strata = [[log(full / reduced) for full, reduced in pairs[suite]] for suite in suites]
    observed = sum(median(row) for row in strata)
    rng = random.Random("20261213:test:e1:full_vs_regression")
    extreme = 0
    for _ in range(expected["draws"]):
        score = sum(median([-d if rng.getrandbits(1) else d for d in row]) for row in strata)
        extreme += abs(score) >= abs(observed)
    assert isclose(observed, expected["statistic"], abs_tol=0.000000000001)
    assert extreme == expected["extreme"]
    print(
        f"Statistic {observed:.2f}. Extreme swaps {extreme} of {expected['draws']:,}. "
        f"Paired p is {extreme + 1} in {expected['draws'] + 1:,}"
    )


def count_marks(audit, selected):
    """Check the recorded comparison marks and costs for the selected pairs."""
    rows = audit["selected"]
    assert {(r["step"], r["attempt"]) for r in rows} == selected
    changed = sum(row["changed"] for row in rows)
    fields = Counter(f for row in rows for f in row["fields"])
    kinds = Counter(k for row in rows for k in row["sequence_kinds"])
    assert changed == 55 and [fields[k] for k in ("body", "sequence", "site")] == [54, 35, 5]
    assert kinds == {"query order": 30, "status": 5}
    confirmations = audit["confirmations"]
    assert len(confirmations) == 55 and sum(a["confirmed_changed"] for a in confirmations) == 54
    print(
        f"{changed} of {len(rows)} selected arms marked. Body {fields['body']}, sequence {fields['sequence']}, "
        f"failure site {fields['site']}. Sequence: {kinds['query order']} query order and {kinds['status']} status."
    )
    print(f"{len(confirmations)} confirmations, {sum(a['confirmed_changed'] for a in confirmations)} marked again")
    print(
        f"Selected clocks include {sum(a['reset_seconds'] for a in rows):.1f} seconds of resets and "
        f"{sum(a['jvm_seconds'] for a in rows):.1f} seconds of Java test processes"
    )


def main():
    """Recount the timing table from the first valid pair in each frozen round."""
    directory = ROOT / "data/timing"
    attempts = json.loads((directory / "receipts.json").read_text())
    expected = json.loads((directory / "expected.json").read_text())
    with gzip.open(directory / "clock_events.csv.gz", "rt", newline="") as stream:
        events = list(csv.DictReader(stream))
    with (directory / "gate.csv").open(newline="") as stream:
        gate = list(csv.DictReader(stream))
    assert len(attempts) == 171 and len(gate) == 2 and events
    valid = defaultdict(lambda: defaultdict(dict))
    attempts_by_key = {}
    first_arms = defaultdict(dict)
    chosen = set()
    selected_pairs = {}
    first_pairs = {}
    audit = json.loads((ROOT / "data/audit/regression.json").read_text())
    for evidence in attempts:
        row, clock, receipt = (evidence[k] for k in ("attempt", "clock", "receipt"))
        key = (row["suite"], row["round"])
        if row["phase"] != "confirmation" and row["attempt"] == 1:
            first_arms[key][row["arm"]] = clock["seconds"]
        if row["valid"] and row["phase"] != "confirmation":
            assert 0 <= clock["load"] < 1 and clock["seconds"] > 0
            assert not receipt["harness_exit"] and not receipt["timeouts"] and not receipt["transport_errors"]
            assert receipt["expected"] == receipt["observed"]
            valid[key][row["attempt"]][row["arm"]] = (clock["seconds"], len(receipt["expected"]))
            attempts_by_key[key, row["attempt"], row["arm"]] = row["step"]
    results = defaultdict(list)
    for (suite, rnd), retries in valid.items():
        first = min(n for n, pair in retries.items() if set(pair) == {"full", "regression"})
        pair = retries[first]
        results[suite].append((rnd, first, pair["full"], pair["regression"]))
        for arm in pair:
            chosen.add((attempts_by_key[(suite, rnd), first, arm], first))

    rows = []
    for suite, expected_row in expected.items():
        pairs = sorted(results[suite])
        assert len(pairs) == 5, suite
        assert [p[1] for p in pairs] == expected_row["selected_tries"]
        full = [p[2][0] for p in pairs]
        small = [p[3][0] for p in pairs]
        ftests = {p[2][1] for p in pairs}
        rtests = {p[3][1] for p in pairs}
        assert len(ftests) == len(rtests) == 1
        ftests, rtests = ftests.pop(), rtests.pop()
        assert full + small == expected_row["clocks"]
        selected_pairs[suite] = list(zip(full, small, strict=True))
        first_pairs[suite] = [
            (first_arms[suite, rnd]["full"], first_arms[suite, rnd]["regression"]) for rnd, *_ in pairs
        ]
        fmed, rmed = median(full), median(small)
        saved = 100 * median(1 - r / f for f, r in zip(full, small, strict=True))
        dropped = 100 * (1 - rtests / ftests)
        row = [
            suite,
            f"{fmed:.1f}",
            f"{min(full):.0f}:{max(full):.0f}",
            f"{rmed:.1f}",
            f"{min(small):.0f}:{max(small):.0f}",
            f"{saved:.1f}",
            f"{dropped:.1f}",
        ]
        assert row[1:] == expected_row["display"], (row, expected_row["display"])
        rows.append(row)
        print(" | ".join(row))
    output = ROOT / "out"
    output.mkdir(exist_ok=True)
    with (output / "table3.csv").open("w", newline="") as stream:
        csv.writer(stream).writerows(
            [
                [
                    "Suite",
                    "Full median",
                    "Full range",
                    "Reduced median",
                    "Reduced range",
                    "Saved percent",
                    "Dropped percent",
                ],
                *rows,
            ]
        )
    print(f"Table III matches {len(rows)} suites and {len(valid)} selected pairs from {len(attempts)} receipts")
    repeats = sum(rnd[1] > 1 for pairs in results.values() for rnd in pairs)
    assert repeats == 13
    print(f"{repeats} replaced pairs. Retained {len(events)} clock event rows and {len(gate)} window gate rows")
    paired_test(selected_pairs, audit["paired_test"])
    print("Sensitivity with all first pairs restored")
    paired_test(first_pairs, audit["first_pair_test"])
    count_marks(audit, chosen)


if __name__ == "__main__":
    main()
