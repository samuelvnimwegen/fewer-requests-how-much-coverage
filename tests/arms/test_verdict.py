import pytest

from lesstests.arms.verdict import Verdict

YES, NO = Verdict(True), Verdict(False)


@pytest.mark.parametrize(
    ("verdicts", "joined"),
    [
        ([YES, YES], YES),
        ([YES, Verdict.pending("x")], Verdict.pending("x")),
        ([Verdict.pending("x"), NO], NO),
        ([], YES),
    ],
)
def test_verdicts_join(verdicts: list[Verdict], joined: Verdict) -> None:
    """Requirement: Pending stays pending with its reason unless something is already no."""
    assert Verdict.all(verdicts) == joined


def test_bound_decides_only_when_the_evidence_does() -> None:
    """Requirement: Yes needs the low end, no needs the high end to miss, everything between is pending."""
    assert Verdict.bound(5, 9, 5, "r") == YES
    assert Verdict.bound(3, 4, 5, "r") == NO
    assert Verdict.bound(3, 5, 5, "r") == Verdict.pending("r")
    assert Verdict.pending("r").word == "pending: r"
