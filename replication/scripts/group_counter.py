"""Exact group counts adapted from the study's offline census."""

from collections import Counter, defaultdict
from functools import lru_cache
from itertools import accumulate
from math import comb
from operator import neg, sub

if not __debug__:
    raise SystemExit("Assertions are disabled. Run Python without -O or PYTHONOPTIMIZE.")


def random_dist(pool, size, labels):
    """Count group outcomes over all picks of a given size.

    Returns:
        Counts keyed by the number of groups reached.
    """
    sizes = Counter(labels.values())
    unlabelled = sub(pool, len(labels))
    counts = {(n, 0): comb(unlabelled, n) for n in range(min(unlabelled, size) + 1)}
    for group_size in sizes.values():
        updated = defaultdict(int)
        for (used, hits), ways in counts.items():
            for n in range(min(group_size, sub(size, used)) + 1):
                updated[used + n, hits + bool(n)] += ways * comb(group_size, n)
        counts = updated
    result = {h: ways for (n, h), ways in counts.items() if n == size}
    assert sum(result.values()) == comb(pool, size)
    return result


def tied_dist(items, costs, labels, size, target, request_count):
    """Count group outcomes over picks tied on size, coverage and requests.

    Returns:
        Counts keyed by the number of groups reached.
    """
    members = Counter((frozenset(items[t]), costs[t], labels.get(t)) for t in sorted(items))
    keys = list(members)
    carriers = defaultdict(set)
    for index, (covered, _, label) in enumerate(keys):
        for item in covered:
            carriers["item", item].add(index)
        if label is not None:
            carriers["label", label].add(index)
    touch = [{key for key, indices in carriers.items() if i in indices} for i in range(len(keys))]
    order = []
    left = set(range(len(keys)))
    opened = set()
    while left:

        def cost(i, opened=opened):
            active = {key for key in opened | touch[i] if carriers[key] & left.difference({i})}
            return len(active), neg(len(touch[i] & opened)), i

        index = min(left, key=cost)
        order.append(index)
        left.remove(index)
        opened = {key for key in opened | touch[index] if carriers[key] & left}

    bits = {key: 1 << j for j, key in enumerate(carriers)}
    steps = []
    for pos, index in enumerate(order):
        last = [key for key in touch[index] if not carriers[key].intersection(order[pos + 1 :])]
        item_end = sum(bits[key] for key in last if key[0] == "item")
        label_end = sum(bits[key] for key in last if key[0] == "label")
        steps.append(
            (members[keys[index]], keys[index][1], sum(bits[key] for key in touch[index]), item_end, label_end)
        )

    limits = []
    for i in range(len(steps) + 1):
        tolls = sorted(cost for n, cost, *_ in steps[i:] for _ in range(n))
        limits.append((list(accumulate(tolls, initial=0)), list(accumulate(reversed(tolls), initial=0))))

    @lru_cache(None)
    def count(i, mask, loss, tests, requests):
        low, high = limits[i]
        if loss < 0 or tests < 0 or tests >= len(low) or not low[tests] <= requests <= high[tests]:
            return ()
        if i == len(steps):
            return () if loss else (1,)
        n, cost, add, item_end, label_end = steps[i]
        result = []
        for kept in range(min(n, tests) + 1):
            now = mask | add if kept else mask
            child = count(
                i + 1,
                now & ~(item_end | label_end),
                sub(loss, (item_end & ~now).bit_count()),
                sub(tests, kept),
                sub(requests, kept * cost),
            )
            if child:
                shift = (now & label_end).bit_count()
                missing = max(0, sub(len(child) + shift, len(result)))
                result.extend([0] * missing)
                weight = comb(n, kept)
                for hit, ways in enumerate(child):
                    result[hit + shift] += weight * ways
        return tuple(result)

    saved = count(0, 0, sub(len(set().union(*items.values())), target), size, request_count)
    count.cache_clear()
    return {i: value for i, value in enumerate(saved) if value}
