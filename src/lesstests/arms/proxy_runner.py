"""Runs a handed in Java suite under the changed answers of the tool's own proxy, on PetStore or Fineract."""

from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any, Protocol

from lesstests.arms.handin import FaultSetRef, HandedInSuite, HandInError
from lesstests.arms.scoring import KillTable
from lesstests.faults.faults import FaultFamily
from lesstests.faults.run import CATCHES, FaultPlan
from lesstests.subject.java import Overlay


class PairSession(Protocol):
    """The part of `FaultSession` this runner uses."""

    def healthy(self, test: str) -> bool:
        """Run one test with no fault.

        Returns:
            Whether it passed.
        """
        ...

    def pair(self, family: FaultFamily, test: str, confirm: bool = True) -> dict[str, Any]:
        """Run one test with a healthy control and then with the family changed.

        Returns:
            The paired measurement with its verdict.
        """
        ...


class ProxyAnswersRunner:
    """Every test of the suite runs alone after a reset, as the tool runs old tests. A family is caught when one does.

    The tool has no harmless changes, so false alarms stay unknown.
    """

    harmless: tuple[str, ...] = ()

    def __init__(self, session: PairSession, plan: FaultPlan, tests: Sequence[str], fault_set: str) -> None:
        """Keep the session, the planned families and the test ids of the handed in suite."""
        self._session = session
        self._tests = tuple(tests)
        self._fault_set = fault_set
        self._families = {KillTable.family_id(asdict(trial.family)): trial.family for trial in plan.trials}

    @staticmethod
    def overlay(handin: HandedInSuite) -> Overlay:
        """Put the handed in suite where the project compiles it.

        Returns:
            The overlay for `FaultSession.open`.

        Raises:
            HandInError: If the manifest names no target folder or no tests.
        """
        manifest = handin.manifest
        if manifest.target is None or not manifest.tests:
            raise HandInError(f"{handin.name}: a Java suite needs `target` and `tests` in its manifest")
        return Overlay(handin.suite, str(Path(manifest.target)))

    def faults(self, ref: FaultSetRef) -> tuple[str, ...]:
        """List the planned families.

        Returns:
            The family ids, as in `kills.json`.

        Raises:
            ValueError: If the set is not the changed answers of this plan.
        """
        if ref.name != self._fault_set:
            raise ValueError(f"This runner only puts in the changed answers named {self._fault_set}, not {ref.name}")
        return tuple(self._families)

    def healthy(self) -> bool:
        """Run every test alone with no fault.

        Returns:
            Whether all passed.
        """
        return all(self._session.healthy(test) for test in self._tests)

    def catches(self, fault_set: str, fault: str) -> bool:
        """Run the tests under one family until one catches it.

        Returns:
            Whether a test caught it with a confirmed failure.
        """
        family = self._families[fault]
        return any(self._session.pair(family, test)["verdict"] in CATCHES for test in self._tests)

    def alarms(self, change: str) -> bool:
        """Refuse, since the tool knows no harmless change.

        Raises:
            ValueError: Always.
        """
        raise ValueError(f"The proxy runner has no harmless change named {change}")
