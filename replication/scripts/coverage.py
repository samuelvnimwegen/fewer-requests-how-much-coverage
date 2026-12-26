"""Repeat coverage counts from the clean item data."""

from collections import Counter
from decimal import Decimal
from math import comb
from operator import neg, sub
from statistics import median

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


def covered(items, pick):
    """Find the items reached by a pick.

    Returns:
        The union of the selected item sets.
    """
    return set().union(*(items[t] for t in pick))


def selection(items, requests, target, with_bounds):
    """Solve the cover by test count, then request count.

    Returns:
        The optimal counts and optionally the tied loss bounds.

    """
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp

    names = sorted(items)
    ones = np.ones(len(names))
    costs = np.array([requests[t] for t in names])
    wanted = np.array([[item in items[t] for t in names] for item in sorted(target)], dtype=float)
    required = LinearConstraint(wanted, 1, np.inf)

    def solve(cost, constraints):
        result = milp(cost, constraints=constraints, integrality=np.ones(len(cost)), bounds=Bounds(0, 1))
        if result.status != 0:
            raise RuntimeError(result.message)
        return round(result.fun)

    count = solve(ones, [required])
    sized = LinearConstraint(ones, count, count)
    sent = solve(costs, [required, sized])
    if not with_bounds:
        return count, sent

    full = sorted(covered(items, names))
    width = len(full)
    constrained = [
        LinearConstraint(np.pad(c.A, ((0, 0), (0, width))), c.lb, c.ub)
        for c in (required, sized, LinearConstraint(costs, sent, sent))
    ]
    linked = []
    upper = []
    for pos, item in enumerate(full):
        carrier = [i for i, t in enumerate(names) if item in items[t]]
        for i in carrier:
            row = np.zeros(len(names) + width)
            row[len(names) + pos], row[i] = 1, neg(1)
            linked.append(row)
        row = np.zeros(len(names) + width)
        row[len(names) + pos], row[carrier] = neg(1), 1
        upper.append(row)
    links = LinearConstraint(np.array(linked + upper), 0, np.inf)
    objective = np.concatenate([np.zeros(len(names)), np.ones(width)])
    most = abs(solve(np.negative(objective), [*constrained, links]))
    least = solve(objective, [*constrained, links])
    return count, sent, sub(width, most), sub(width, least)


def suite_items(suite):
    """Read the items reached by each test.

    Returns:
        Item sets keyed by test alias.
    """
    return {t: set(map(tuple, row["items"])) for t, row in suite["tests"].items()}


def table(data):
    """Recount the full, regression and smoke results from saved items.

    Returns:
        The printed rows in suite order.
    """
    result = []
    for name, suite in data.items():
        items = suite_items(suite)
        cost = {t: row["requests"] for t, row in suite["tests"].items()}
        full = covered(items, items)
        operations = {it for it in full if it[0] == "operation"}
        reg, smoke = (suite["picks"][key] for key in ("regression", "smoke"))
        assert covered(items, reg) == full
        assert operations <= covered(items, smoke)
        optimum_reg = selection(items, cost, full, False)
        scount, scost, lo, hi = selection(items, cost, operations, True)
        assert optimum_reg == (len(reg), sum(cost[t] for t in reg))
        assert (scount, scost) == (len(smoke), sum(cost[t] for t in smoke))
        saved_loss = len(full.difference(covered(items, smoke)))
        assert lo <= saved_loss <= hi
        values = (
            len(items),
            sum(cost.values()),
            len(full),
            *optimum_reg,
            scount,
            scost,
            lo if hi == lo else f"{lo} to {hi}",
        )
        result.append([name, *map(str, values)])
    return result


def greedy(items, requests, limit):
    """Choose tests by new coverage, request cost and alias.

    Returns:
        The selected test aliases in order.
    """
    left = dict(items)
    reached = set()
    pick = []
    while len(pick) < limit:
        best = min(left, key=lambda t: (neg(len(left[t].difference(reached))), requests[t], t))
        if reached and not left[best].difference(reached):
            reached.clear()
            continue
        reached.update(left.pop(best))
        pick.append(best)
    return pick


def figure(data):
    """Compute coverage losses for the sampled and exact figure arms.

    Returns:
        The coverage rows for the six amplified suites.
    """
    output = []
    for name, suite in data.items():
        if "EvoMaster" in name:
            continue
        items = suite_items(suite)
        costs = {t: row["requests"] for t, row in suite["tests"].items()}
        support = Counter(item for values in items.values() for item in values)
        pool = len(items)
        for budget in (25, 50, 75):
            pick = suite["picks"][str(budget)]
            k = len(pick)
            controls = {"Reduce": [pick], "Greedy": [greedy(items, costs, k)]}
            for arm, label in (("fast++", "FAST++"), ("random", "Random")):
                draws = [r for r in suite["draws"] if r["budget"] == budget and r["arm"] == arm]
                assert sorted(r["draw"] for r in draws) == list(range(1, 31))
                controls[label] = [r["tests"] for r in draws]
            denominator = comb(pool, k)
            numerator = sum(comb(sub(pool, n), k) for n in support.values())
            exact = float(f"{Decimal(numerator) / Decimal(denominator):.12f}")
            for arm, picks in controls.items():
                assert all(len(set(p)) == k for p in picks)
                losses = sorted(float(sub(len(support), len(covered(items, p)))) for p in picks)
                half = max(len(losses) // 2, 1)
                centre = exact if arm == "Random" else median(losses)
                low, lower, upper, high = losses[0], median(losses[:half]), median(losses[neg(half) :]), losses[neg(1)]
                output.append(
                    dict(
                        suite=name,
                        items_full=len(support),
                        budget=budget,
                        version=arm,
                        draws=len(losses),
                        centre_share=centre / len(support),
                        low_share=low / len(support),
                        lower_quarter_share=lower / len(support),
                        upper_quarter_share=upper / len(support),
                        high_share=high / len(support),
                    )
                )
    return output
