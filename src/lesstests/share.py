"""Plan shared setup from isolated Java test recordings."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(slots=True)
class Trace:
    """One invocation and its shareable prefix keys."""

    name: str
    passed: bool
    keys: list
    calls: list
    refills: list
    exclusion: str | None

    @classmethod
    def read(cls, record, rename, barrier):
        """Read a test and track the request or answer where each value first appeared.

        Returns:
            A trace whose keys only cover calls strictly before the last.
        """
        origins = {}
        keys, calls, refills = [], [], []
        exclusion = "recording error" if record["errors"] else None
        eligible = record["outcome"] == "passed" and not record["errors"]
        for index, exchange in enumerate(record["exchanges"]):
            request = exchange["request"]
            method, target = request["method"], request["target"]
            family = urlsplit(target).path.strip("/").split("/")[0]
            refill = method == "GET" and urlsplit(target).path == "/createdb"
            calls.append((family, refill or method not in {"GET", "HEAD", "OPTIONS"}))
            refills.append(refill)
            headers = request["headers"]
            if eligible and index + 1 < len(record["exchanges"]):
                if barrier and refill:
                    exclusion = "refill barrier"
                elif any(v == "<redacted>" for _, v in headers):
                    exclusion = "redacted header"
            eligible &= not (barrier and refill) and all(v != "<redacted>" for _, v in headers)
            body = request["body"]
            if rename and any(k.lower() == "content-type" and "json" in v.lower() for k, v in headers):
                try:
                    parsed = json.loads(body.get("text", ""))
                except ValueError:
                    pass
                else:
                    fields = []
                    for path, value in leaves(parsed):
                        key = encoded(value)
                        origin = origins.setdefault(key, ("input", index, path))
                        fields.append((path, type(value).__name__, origin))
                    body = fields
            if eligible and index + 1 < len(record["exchanges"]):
                keys.append(encoded([method, target, headers, body]))
            response = exchange["response"]["body"]
            try:
                parsed = json.loads(response.get("text", ""))
            except ValueError:
                continue
            for path, value in leaves(parsed):
                origins.setdefault(encoded(value), ("response", index, path))
        return cls(record["test"], record["outcome"] == "passed", keys, calls, refills, exclusion)


class Share:
    """Build trees in stable order, splitting when the predicted order has a cycle."""

    @staticmethod
    def plan(traces):
        """Plan the suite.

        Returns:
            Trees with the cache node for every shared prefix position and cost totals.
        """
        trees = []
        groups = defaultdict(list)
        reasons = {}
        for trace in traces:
            reason = "failed alone" if not trace.passed else (trace.exclusion or "no matching setup")
            for index in groups[trace.keys[0]] if trace.keys else ():
                members, graph = trees[index]
                trial = {key: set(value) for key, value in graph.items()}
                trial[trace.name] = set()
                for other in members:
                    if precedence(trace, other):
                        trial[other.name].add(trace.name)
                    if precedence(other, trace):
                        trial[trace.name].add(other.name)
                try:
                    list(TopologicalSorter(trial).static_order())
                except CycleError:
                    reason = "predicted conflict"
                    continue
                members.append(trace)
                trees[index] = members, trial
                break
            else:
                if trace.keys:
                    groups[trace.keys[0]].append(len(trees))
                trees.append(([trace], {trace.name: set()}))
            reasons[trace.name] = reason
        root_counts = Counter(trace.keys[0] for trace in traces if trace.keys)
        output = []
        alone = Counter()
        full = sum(len(t.calls) for t in traces)
        saved = cached_refills = 0
        for members, graph in trees:
            by_name = {trace.name: trace for trace in members}
            nodes = {}
            rows = []
            for name in TopologicalSorter({k: sorted(v) for k, v in graph.items()}).static_order():
                trace = by_name[name]
                path = []
                for i in range(len(trace.keys)):
                    prefix = tuple(trace.keys[: i + 1])
                    if prefix in nodes:
                        saved += 1
                        cached_refills += int(trace.refills[i])
                    path.append(nodes.setdefault(prefix, len(nodes)))
                rows.append({"test": name, "prefix_nodes": path})
            reason = reasons[members[0].name] if len(members) == 1 else None
            if reason:
                first = members[0]
                if first.keys and root_counts[first.keys[0]] > 1:
                    reason = "predicted conflict"
                alone[reason] += 1
            output.append({"members": rows, "alone_reason": reason})
        return {
            "tests": len(traces),
            "requests": full,
            "planned_requests": full - saved,
            "planned_resets": len(trees),
            "refills": sum(sum(t.refills) for t in traces),
            "cached_refills": cached_refills,
            "earlier_refills": sum(sum(t.refills[:-1]) for t in traces),
            "alone": dict(alone),
            "trees": output,
        }


class ShareCommand:
    """Write the offline shared setup forest for a recorded suite."""

    name = "share"
    help = "plan shared setup from a Java suite recording"

    def add_arguments(self, parser):
        """Declare the recording and matching rules."""
        parser.add_argument("--recording", type=Path, required=True)
        parser.add_argument("--exact", action="store_true")
        parser.add_argument("--refill-barrier", action="store_true")
        parser.add_argument("--out", type=Path, required=True)

    def run(self, args):
        """Write a plan with all original invocations and the predicted costs.

        Raises:
            ValueError: When the folder contains no recorded invocations.
        """
        files = sorted((args.recording / "tests").glob("*.json"))
        if not files:
            raise ValueError("Recording contains no tests")
        traces = [Trace.read(json.loads(f.read_text()), not args.exact, args.refill_barrier) for f in files]
        args.out.write_text(json.dumps(Share.plan(traces), indent=2) + "\n")


def encoded(value):
    """Encode a JSON value without losing its type.

    Returns:
        Stable text for use in a matching key.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def leaves(value, path=()):
    """Walk the scalar values and empty containers of a JSON document.

    Yields:
        The path and value of each leaf.
    """
    if isinstance(value, dict) and value:
        for name in sorted(value):
            yield from leaves(value[name], (*path, name))
    elif isinstance(value, list) and value:
        for index, item in enumerate(value):
            yield from leaves(item, (*path, index))
    else:
        yield path, value


def precedence(left, right):
    """Predict an order from calls that follow the common prefix.

    Returns:
        Whether the left invocation needs to precede the right invocation.
    """
    shared = 0
    for a, b in zip(left.keys, right.keys, strict=False):
        if a != b:
            break
        shared += 1
    for read, _ in left.calls[shared:]:
        for write, mutates in right.calls[shared:]:
            if mutates and (write == "createdb" or read == write):
                return True
    return False


if __name__ == "__main__":
    command = ShareCommand()
    parser = argparse.ArgumentParser(description=command.help)
    command.add_arguments(parser)
    command.run(parser.parse_args())
