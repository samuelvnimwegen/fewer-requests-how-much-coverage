"""Turn the comparison of a timed arm with its isolated controls into the deltas a timing stage reads."""

from dataclasses import dataclass, field
from itertools import combinations

from lesstests.share_compare import Observations


@dataclass(slots=True)
class Preservation:
    """Compare every test of one arm with the first control, masked by the second control."""

    reference: dict
    control: dict
    listed: frozenset = frozenset()
    masks: dict = field(default_factory=dict)

    @staticmethod
    def learn(runs):
        """Learn the mask of one listed test from its isolated runs, only from pairs with the same outcome.

        A field joins when it differs between two such runs at a call with the same method, target and status, the
        rule of the frozen mask. Never pass a shared or a timed run here.

        Each key stays bound to the method, target and response status of the call it was learned on.

        Returns:
            The keys the mask holds, each mapped to its call's method, target and status.
        """
        mask = {}
        for a, b in combinations(runs, 2):
            if a["outcome"] == b["outcome"]:
                for key in Observations.differences(a, b, b)["masked"]:
                    call = a["exchanges"][key[0]]
                    mask[tuple(key)] = (
                        call["request"]["method"],
                        call["request"]["target"],
                        call["response"]["status"],
                    )
        return mask

    @staticmethod
    def requests(record):
        """Name the method and target of every call, which no mask may excuse.

        Returns:
            A mapping from call and field to the request value.
        """
        result = {}
        for i, exchange in enumerate(record["exchanges"]):
            result[i, "request", "method"] = exchange["request"]["method"]
            result[i, "request", "target"] = exchange["request"]["target"]
        return result

    @classmethod
    def moved(cls, original, current):
        """List the request fields where two traces differ.

        Returns:
            The changed request keys, in a stable order.
        """
        a, b = cls.requests(original), cls.requests(current)
        return sorted((k for k in a.keys() | b.keys() if a.get(k) != b.get(k)), key=str)

    @staticmethod
    def kind(key):
        """Name the part of an observation that a changed key belongs to.

        Returns:
            One of outcome, assertion, calls, request or answer.
        """
        if len(key) == 3 and key[1] == "request":
            return "request"
        return {("outcome",): "outcome", ("checks",): "assertion", ("calls",): "calls"}.get(tuple(key), "answer")

    def matched(self, test, observed):
        """Name the control whose whole trace this one equals, under the other control's mask and the learned mask.

        The method and target of every call must equal that control's, since a mask covers answers only.

        Returns:
            "reference" or "control", or None when the trace was not seen.
        """
        mask = self.bound(test, observed)
        pairs = (
            ("reference", self.reference[test], self.control[test]),
            ("control", self.control[test], self.reference[test]),
        )
        for name, a, b in pairs:
            changed = {tuple(k) for k in Observations.differences(a, observed, b)["changed"]}
            if not self.moved(a, observed) and not changed - mask:
                return name
        return None

    def bound(self, test, observed):
        """Keep the learned keys whose call in this trace has the method, target and status they were learned on.

        Returns:
            The keys that may excuse a change in this trace.
        """
        learned = self.masks.get(test, {})
        if not isinstance(learned, dict):
            return set(learned)
        exchanges = observed["exchanges"]
        return {
            key
            for key, alignment in learned.items()
            if key[0] < len(exchanges)
            and (
                exchanges[key[0]]["request"]["method"],
                exchanges[key[0]]["request"]["target"],
                exchanges[key[0]]["response"]["status"],
            )
            == tuple(alignment)
        }

    def seen(self, test, observed):
        """Check whether a whole trace equals one already seen in either control.

        Returns:
            True when matched names a control.
        """
        return self.matched(test, observed) is not None

    def listed_log(self, observed):
        """Log every listed test of an arm: raw changes against each control, the mask, the match and the decision.

        Returns:
            One entry per listed test in the arm, with keys as lists of strings.
        """
        log = []
        for test in sorted(self.listed & set(observed)):
            raw = {}
            for name, a in (("reference", self.reference[test]), ("control", self.control[test])):
                keys = Observations.differences(a, observed[test])["changed"] + self.moved(a, observed[test])
                raw[name] = [[str(part) for part in key] for key in keys]
            matched = self.matched(test, observed[test])
            learned = self.masks.get(test, {})
            applied = sorted(
                [str(part) for part in (*key, *learned[key])]
                for key in self.bound(test, observed[test])
                if isinstance(learned, dict)
            )
            log.append(
                {
                    "test": test,
                    "raw": raw,
                    "applied": applied,
                    "mask": sorted([str(part) for part in key] for key in self.masks.get(test, set())),
                    "matched": matched,
                    "decision": "seen" if matched else "triggers",
                }
            )
        return log

    def split(self, observed):
        """Apply rule 5 of the timing erratum: a listed test whose trace was seen does not trigger a confirmation.

        Returns:
            The deltas that trigger and the logged deltas of listed tests whose trace was seen.
        """
        triggering, logged = [], []
        for delta in self.deltas(observed):
            seen = delta["test"] in self.listed and self.seen(delta["test"], observed[delta["test"]])
            (logged if seen else triggering).append(delta)
        return triggering, logged

    def deltas(self, observed):
        """List one delta per test and kind of change, without the values.

        Returns:
            Deltas with the test, the kind and the changed keys.

        Raises:
            ValueError: When the arm, the reference and the control hold different tests.
        """
        if not observed or set(observed) != set(self.reference) or set(observed) != set(self.control):
            raise ValueError("The arm and its controls hold different tests")
        result = []
        for test in sorted(observed):
            changed = Observations.differences(self.reference[test], observed[test], self.control[test])["changed"]
            changed += self.moved(self.reference[test], observed[test])
            kinds = {}
            for key in changed:
                kinds.setdefault(self.kind(key), []).append([str(part) for part in key])
            result += [{"test": test, "kind": kind, "keys": keys} for kind, keys in sorted(kinds.items())]
        return result
