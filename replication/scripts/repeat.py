"""Build and check one or all offline results from the package root."""

import csv
import json
import math
import os
import sys
from pathlib import Path

os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

import coverage
import ties

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
HEADERS = {
    "table2": [
        "Suite",
        "Full tests",
        "Full requests",
        "Full items",
        "Regression tests",
        "Regression requests",
        "Smoke tests",
        "Smoke requests",
        "Smoke items lost",
    ],
    "table6": ["Reading", "Tests", "Groups", "Gap", "Below", "Reduce percent", "A12"],
    "table7": ["Suites", "Count", "Size above", "Size gap", "Lengths above", "Lengths gap", "Items gap"],
}


def read(name):
    """Read a saved analysis ledger.

    Returns:
        The decoded ledger.
    """
    return json.loads((ROOT / "data" / f"{name}.json").read_text())


def put(name, table):
    """Write rows to a CSV in the output folder."""
    with (OUT / name).open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerows(table)


def compare_table(name, actual, expected):
    """Check and write a table against its printed rows.

    Raises:
        SystemExit: If the rows differ from their printed reference.
    """
    if actual != expected:
        for index, (made, saved) in enumerate(zip(actual, expected, strict=False), 1):
            if made != saved:
                print(f"Row {index} computed {made!r} from evidence. Printed reference {saved!r}.")
        raise SystemExit(f"{name} differs from its printed reference")
    put(f"{name}.csv", [HEADERS[name], *actual])
    for row in actual:
        print(" | ".join(row))
    print(f"{name} matches all {len(actual)} printed rows")


def keyed(actual, expected, fields):
    """Match computed figure rows to their printed keys and values.

    Returns:
        The computed rows in reference order.

    Raises:
        ValueError: If a key or value differs.
    """

    def key(row):
        return tuple(str(row[col]) for col in fields)

    lookup = {key(row): row for row in actual}
    if len(lookup) != len(actual) or set(lookup) != {key(row) for row in expected}:
        raise ValueError(f"Figure keys differ for {fields}")
    ordered = []
    for reference in expected:
        row = lookup[key(reference)]
        for field, printed in reference.items():
            value = row[field]
            if str(value) == printed:
                continue
            if not isinstance(value, float) or not math.isclose(
                value, float(printed), rel_tol=1 / 10**12, abs_tol=1 / 10**12
            ):
                raise ValueError(f"Figure {key(row)} {field} expected {printed} received {value}")
        ordered.append(row)
    return ordered


def compare_figure(items, groups, faults, reference):
    """Check both figure datasets and draw the figure."""
    import render

    a = keyed(coverage.figure(items), reference["figure_a"], ("suite", "budget", "version"))
    b = keyed(ties.figure(groups, faults), reference["figure_b"], ("study", "row", "suite"))
    put("rq2_coverage_eight.csv", [a[0].keys(), *(row.values() for row in a)])
    put("rq2_ties_strip.csv", [b[0].keys(), *(row.values() for row in b)])
    render.Rq2Figure.build()
    print(f"Figure 2 inputs match {len(a)} coverage rows and {len(b)} strip rows")
    print("Figure 2 written to out/fig_rq2.pdf")


def main():
    """Run the requested result check and write its outputs.

    Raises:
        SystemExit: If the requested command is unknown.
    """
    choices = {"table2", "table6", "table7", "figure2", "all"}
    if len(sys.argv) != 2 or sys.argv[1] not in choices:
        raise SystemExit("Use python scripts/repeat.py table2, table6, table7, figure2 or all")
    command = sys.argv[1]
    reference = read("reference")
    OUT.mkdir(exist_ok=True)
    for name, source_name, module, source in (
        ("table2", "table2", coverage.table, "coverage"),
        ("table6", "table4", ties.group_rows, "groups"),
        ("table7", "table5", ties.fault_rows, "faults"),
    ):
        if command in (name, "all"):
            data = read(source)
            if name == "table6":
                ties.check_group_counts(data, read("coverage"))
            compare_table(name, module(data), reference[source_name])
    if command in ("figure2", "all"):
        compare_figure(read("coverage"), read("groups"), read("faults"), reference)


if __name__ == "__main__":
    main()
