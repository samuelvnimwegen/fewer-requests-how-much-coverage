"""Repeat the tables of ties and the figure strip from their exact inputs."""

from collections import defaultdict
from fractions import Fraction
from math import comb, prod
from operator import sub
from statistics import mean

from group_counter import random_dist, tied_dist

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


RULES = (
    ("group", "All five"),
    ("bug", "First grouping"),
    ("coarse_bug", "Pairs joined"),
    ("both_deviation", "Both raters: deviation"),
    ("both_broad", "or status 500"),
)
SUITES = ("PetStore single", "PetStore multi", "Booker single", "Booker multi", "VAmPI multi")
BLOCKS = (
    "FastAPI",
    "NestJS",
    "Todo",
    "Booker generated",
    "Booker maintainer",
    "FastAPI developer",
    "Fineract held out",
)


def hist_mean(hist):
    """Compute the mean of a histogram.

    Returns:
        The exact weighted mean.
    """
    return Fraction(sum(int(value) * count for value, count in hist.items()), sum(hist.values()))


def effect(left, right):
    """Compare outcomes across two histograms.

    Returns:
        The probability of a higher outcome with half weight for ties.
    """
    wins = sum(m * n for x, m in left.items() for y, n in right.items() if int(x) > int(y))
    ties = sum(m * right.get(x, 0) for x, m in left.items())
    return Fraction(2 * wins + ties, 2 * sum(left.values()) * sum(right.values()))


def gap(left, right, base):
    """Compare two means as a percentage of the reference.

    Returns:
        The scaled difference.
    """
    return 100 * sub(left, right) / base


def group_gap(cell):
    """Compute the group difference between tied and Random picks.

    Returns:
        The difference as a percentage of the total groups.
    """
    return gap(hist_mean(cell["tied"]), hist_mean(cell["random"]), cell["groups"])


def group_rows(data):
    """Summarize tied picks and Random draws for the labelled groups.

    Returns:
        The printed group comparison rows.
    """

    def row(label, series, individual=False):
        first = [cells[0] for cells in series]
        gaps = [group_gap(c) for cells in series for c in cells if c["groups"]]
        a12 = mean(mean(effect(c["tied"], c["random"]) for c in cells) for cells in series)
        reduce = ""
        if individual:
            reduce = ", ".join(
                str(
                    round(
                        100
                        * Fraction(
                            sum(n for v, n in c["tied"].items() if int(v) <= c["reduce"]), sum(c["tied"].values())
                        )
                    )
                )
                for c in series[0]
            )
        return [
            label,
            str(sum(c["labelled"] for c in first)),
            str(sum(c["groups"] for c in first)),
            f"{float(mean(gaps)):.2f}",
            f"{sum(x < 0 for x in gaps)} of {len(gaps)}",
            reduce,
            f"{float(a12):.2f}",
        ]

    result = [row(name, [data[name]["rules"]["group"]], True) for name in SUITES]
    for key, name in RULES:
        result.append(row(name, [data[s]["rules"][key] for s in SUITES]))
    return result


def expected_faults(faults, strata):
    """Count the expected faults detected by sampling within strata.

    Returns:
        The exact mean number of detected faults.
    """
    possible = prod(comb(len(members), quota) for members, quota in strata)
    misses = sum(prod(comb(len(members.difference(fault)), quota) for members, quota in strata) for fault in faults)
    return Fraction(sub(len(faults) * possible, misses), possible), possible


def fault_gaps(suite, cell):
    """Recount Random controls from the saved fault witnesses.

    Returns:
        The differences and comparisons with the tied picks.
    """
    lengths, items, faults = suite["lengths"], suite["items"], suite["faults"]
    chosen = set(cell["pick"])
    assert len(chosen) == len(cell["pick"])
    assert sum(lengths[t] for t in chosen) == cell["requests"]
    assert len(set().union(*(set(items[t]) for t in chosen))) == cell["target"]
    by_length, by_both = defaultdict(set), defaultdict(set)
    for t, (requests, reached) in enumerate(zip(lengths, items, strict=True)):
        by_length[requests].add(t)
        by_both[requests, len(set(reached))].add(t)
    size_mean, size_count = expected_faults(faults, [(set(range(len(lengths))), len(chosen))])
    length_mean, length_count = expected_faults(faults, [(v, len(chosen & v)) for v in by_length.values()])
    hists = cell["hist"]
    assert (size_mean, size_count) == (hist_mean(hists["size_distribution"]), sum(hists["size_distribution"].values()))
    assert (length_mean, length_count) == (
        hist_mean(hists["length_distribution"]),
        sum(hists["length_distribution"].values()),
    )
    tied = hist_mean(hists["strict"])
    matched_gap = None
    if cell["item_control"]:
        item_mean, possible = expected_faults(faults, [(v, len(chosen & v)) for v in by_both.values()])
        assert (item_mean, possible) == (Fraction(cell["item_control"]["mean"]), cell["item_control"]["possible"])
        matched_gap = gap(tied, item_mean, len(faults))
    low, high = (f(map(int, hists["strict"])) for f in (min, max))
    return (
        gap(tied, size_mean, len(faults)),
        gap(tied, length_mean, len(faults)),
        matched_gap,
        gap(low, size_mean, len(faults)),
        gap(high, size_mean, len(faults)),
    )


def spread(values):
    """Summarize a series of gaps.

    Returns:
        The formatted minimum and maximum, or a single value.
    """
    low, high = min(values), max(values)
    start, end = f"{float(low):.1f}", f"{float(high):.1f}"
    return start if len(values) == 1 else f"{start}:{end}"


def fault_rows(data):
    """Summarize the fault comparisons for the printed blocks.

    Returns:
        The printed fault comparison rows.
    """
    groups = defaultdict(list)
    for suite in data.values():
        cells = [fault_gaps(suite, c) for c in suite["cells"]]
        size, lengths, items = list(zip(*cells, strict=False))[:3]
        groups[suite["block"]].append((mean(size), mean(lengths), mean(items) if items[0] is not None else None))

    output = []
    for label in BLOCKS:
        size, lengths, items = zip(*groups[label], strict=True)
        output.append(
            [
                label,
                str(len(size)),
                str(sum(v > 0 for v in size)),
                spread(size),
                str(sum(v > 0 for v in lengths)),
                spread(lengths),
                spread(items) if items[0] is not None else "",
            ]
        )
    return output


def figure(groups, faults):
    """Assemble the tied pick panel from groups and faults.

    Returns:
        The strip rows for both studies.
    """
    result = []
    for name, suite in groups.items():
        cell = next(c for c in suite["rules"]["group"] if c["budget"] == 50)
        size = hist_mean(cell["random"])
        low, high = (f(map(int, cell["tied"])) for f in (min, max))
        result.append(
            dict(
                study="labelled",
                row="Labelled Bug",
                suite=name,
                gap_size=float(group_gap(cell)),
                low=float(gap(low, size, cell["groups"])),
                high=float(gap(high, size, cell["groups"])),
                gap_length="",
            )
        )
    for name, suite in faults.items():
        cell = next(c for c in suite["cells"] if c["budget"] == 50)
        size, length, _, low, high = fault_gaps(suite, cell)
        block = suite["block"]
        if block in ("FastAPI", "NestJS", "Todo"):
            block = "Benchmark " + block
        elif block.startswith("Booker"):
            block = "Restful Booker"
        result.append(
            dict(
                study="inserted",
                row=block,
                suite=name,
                gap_size=float(size),
                low=float(low),
                high=float(high),
                gap_length=float(length),
            )
        )
    return result


def check_group_counts(data, suites):
    """Recount Random group histograms and the Booker tied histogram."""
    checked = 0
    for name, suite in data.items():
        coverage = suites[name]
        for rule, labels in suite["labels"].items():
            for cell in suite["rules"][rule]:
                pick = coverage["picks"][str(cell["budget"])]
                made = random_dist(len(coverage["tests"]), len(pick), labels)
                saved = {int(k): value for k, value in cell["random"].items()}
                assert made == saved
                checked += 1

    name, budget = "Booker single", 50
    coverage = suites[name]
    pick = coverage["picks"][str(budget)]
    items = {t: set(map(tuple, values["items"])) for t, values in coverage["tests"].items()}
    costs = {t: values["requests"] for t, values in coverage["tests"].items()}
    target = len(set().union(*(items[t] for t in pick)))
    requests = sum(costs[t] for t in pick)
    labels = data[name]["labels"]["group"]
    cell = next(c for c in data[name]["rules"]["group"] if c["budget"] == budget)
    made = tied_dist(items, costs, labels, len(pick), target, requests)
    assert made == {int(k): value for k, value in cell["tied"].items()}
    print(
        f"Table VI checked {checked} Random histograms and {sum(made.values()):,} tied picks at Booker single half size"
    )
