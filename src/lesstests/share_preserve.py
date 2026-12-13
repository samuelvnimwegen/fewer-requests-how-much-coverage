"""Turn the comparison of a timed arm with its isolated controls into the deltas a timing stage reads."""

from dataclasses import dataclass

from lesstests.share_compare import Observations


@dataclass(slots=True)
class Preservation:
    """Compare every test of one arm with the first control, masked by the second control."""

    reference: dict
    control: dict

    @staticmethod
    def kind(key):
        """Name the part of an observation that a changed key belongs to.

        Returns:
            One of outcome, assertion, calls or answer.
        """
        return {("outcome",): "outcome", ("checks",): "assertion", ("calls",): "calls"}.get(tuple(key), "answer")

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
