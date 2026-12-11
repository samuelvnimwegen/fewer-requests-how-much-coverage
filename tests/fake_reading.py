"""The reading rule over the made up kill tables of `fake_arms`."""

from fake_arms import LIMITS, tables

from lesstests.arms.reading import ReadingRule, SystemRules


def rule(public: bool = True, complete: bool = True, harmless: int = 0, required: dict | None = None) -> ReadingRule:
    return ReadingRule(SystemRules(LIMITS, 5, harmless, required or {}), tables(public, complete))
