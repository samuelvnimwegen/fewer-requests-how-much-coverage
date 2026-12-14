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

        Returns:
            The set of keys the mask holds.
        """
        mask = set()
        for a, b in combinations(runs, 2):
            if a["outcome"] == b["outcome"]:
                mask |= {tuple(k) for k in Observations.differences(a, b, b)["masked"]}
        return mask

    @staticmethod
    def kind(key):
        """Name the part of an observation that a changed key belongs to.

        Returns:
            One of outcome, assertion, calls or answer.
        """
        return {("outcome",): "outcome", ("checks",): "assertion", ("calls",): "calls"}.get(tuple(key), "answer")

    def seen(self, test, observed):
        """Check whether a whole trace equals one already seen in either control, under the frozen and learned masks.

        Returns:
            True when one control, masked by the other, shows no changed key outside the test's learned mask.
        """
        pairs = ((self.reference[test], self.control[test]), (self.control[test], self.reference[test]))
        mask = self.masks.get(test, set())
        return any(not {tuple(k) for k in Observations.differences(a, observed, b)["changed"]} - mask for a, b in pairs)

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
            kinds = {}
            for key in changed:
                kinds.setdefault(self.kind(key), []).append([str(part) for part in key])
            result += [{"test": test, "kind": kind, "keys": keys} for kind, keys in sorted(kinds.items())]
        return result
