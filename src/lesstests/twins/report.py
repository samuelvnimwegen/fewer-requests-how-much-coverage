"""Turns the runs of one twin plan into the measures of the design: coverage, cost, safety, stability, findings."""

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lesstests.coverage.restcov import CoverageItem, RestCov, SuiteCoverage
from lesstests.http.api import ApiDescription
from lesstests.http.exchange import Exchange
from lesstests.record.recording import Recording, RestCovLogFolder
from lesstests.subject.java import JavaTest
from lesstests.twins.run import TwinStudy, TwinVerdict


@dataclass(slots=True)
class ItemGain:
    """One family of items: what Reduce lost, what the arm got back and what it reached beyond the full suite."""

    lost: int
    recovered: list[list[str]]
    beyond: list[list[str]]

    @classmethod
    def of(cls, full: set[Any], kept: set[Any], arm: set[Any]) -> "ItemGain":
        """Compare the items of the full suite, the kept tests and the arm.

        Returns:
            The count of lost items and the items the arm got back or reached beyond the full suite.
        """
        return cls(len(full - kept), cls._listed((arm - kept) & full), cls._listed(arm - full))

    @staticmethod
    def _listed(items: set[Any]) -> list[list[str]]:
        return sorted(
            [item.criterion.value, item.key] if isinstance(item, CoverageItem) else item.to_list() for item in items
        )

    def to_dict(self) -> dict[str, Any]:
        """Turn the gain into JSON friendly data.

        Returns:
            The counts and the items.
        """
        counts = {"lost": self.lost, "recovered": len(self.recovered), "beyond": len(self.beyond)}
        return {**counts, "recovered_items": self.recovered, "beyond_items": self.beyond}


class TwinReport:
    """The measures of one arm, from its saved runs and the recording."""

    def __init__(self, study: TwinStudy, recording: Recording, api: ApiDescription) -> None:
        """Keep the study, the recording of the full suite and the description."""
        self._study = study
        self._recording = recording
        self._api = api
        self.verdicts = study.verdicts()

    @property
    def confirmed(self) -> list[TwinVerdict]:
        """The twins that count: stable in the find runs and the same in every check run."""
        return [verdict for verdict in self.verdicts if verdict.confirmed]

    def twin_exchanges(self) -> dict[str, list[Exchange]]:
        """Read the confirmed twins with their answers from the first check run.

        Returns:
            The exchanges per test.
        """
        found: dict[str, list[Exchange]] = {}
        for verdict in self.confirmed:
            run = self._study.runs(self._study.checks[0], verdict.test)
            if run is not None:
                found.setdefault(verdict.test, []).append(run.exchange(verdict.twin.name))
        return found

    def cost(self) -> dict[str, Any]:
        """Count the extra requests per run of the reduced suite and the runs it took to find them.

        Returns:
            The cost.
        """
        cost: dict[str, Any] = {"extra_requests_per_run": len(self.confirmed)}
        for name, stages in (("find", self._study.FIND), ("check", self._study.checks)):
            runs = [
                run for stage in stages for test in self._study.plan.twins if (run := self._study.runs(stage, test))
            ]
            cost[f"{name}_runs"] = len(runs)
            cost[f"{name}_seconds"] = round(sum(run.raw.get("wall", run.raw["seconds"]) for run in runs), 1)
        return cost

    def findings(self) -> list[dict[str, Any]]:
        """List the confirmed twins where the service does what its description forbids, or fails.

        Returns:
            One row per finding: a value outside a limit accepted, one inside refused, or a server error.
        """
        rows = []
        for verdict in self.confirmed:
            status, inside = verdict.status or 0, verdict.twin.inside
            kinds = {
                "server error": status >= 500,
                "accepted outside a limit": inside is False and status < 300,
                "refused inside a limit": inside is True and 400 <= status < 500,
            }
            rows += [
                {"kind": kind, "test": verdict.test, "status": status, **verdict.twin.to_dict()}
                for kind, hit in kinds.items()
                if hit
            ]
        return rows

    def coverage(self, out: Path, restcov: RestCov | None = None, suite: SuiteCoverage | None = None) -> dict[str, Any]:
        """Measure what the kept tests and the confirmed twins reach, against what Reduce lost.

        RESTCov items need RESTCov. Value items are the documented query and header values the requests sent.

        Returns:
            One gain per item family.
        """
        kept = [JavaTest.from_id(test) for test in self._study.plan.kept]
        twins = self.twin_exchanges()
        records = self._recording.records()
        kept_ids = set(self._study.plan.kept)
        full_values = self._api.values(exchange for record in records for exchange in record.exchanges)
        kept_values = self._api.values(e for r in records if r.test.id in kept_ids for e in r.exchanges)
        arm_values = kept_values | self._api.values(e for rows in twins.values() for e in rows)
        gains: dict[str, Any] = {"values": ItemGain.of(set(full_values), set(kept_values), set(arm_values))}
        if restcov is not None and suite is not None:
            logs = self._recording.gather_logs(kept, out / "logs")
            for test, exchanges in twins.items():
                RestCovLogFolder(logs / f"twins-{test}").write(exchanges)
            arm = restcov.measure(logs, out / "restcov").items()
            full, base = suite.full, suite.of(kept)
            gains["restcov"] = ItemGain.of(set(full.items), set(base.items), set(arm.items))
        return {name: gain.to_dict() for name, gain in gains.items()}

    def summary(self) -> dict[str, Any]:
        """Count the verdicts, the unstable share and the tests that failed a check run.

        Returns:
            The summary without coverage.
        """
        counts = Counter(verdict.verdict for verdict in self.verdicts)
        judged = counts["stable"] + counts["unstable"]
        plan = self._study.plan
        return {
            "arm": plan.arm,
            "seed": plan.seed,
            "kept": len(plan.kept),
            "tests_with_twins": len(plan.twins),
            "twins": plan.size,
            "verdicts": dict(counts),
            "confirmed": len(self.confirmed),
            "unstable_share": round(counts["unstable"] / judged, 4) if judged else None,
            "unsafe_tests": self._study.unsafe(),
            "cost": self.cost(),
            "sources": dict(Counter(verdict.twin.source for verdict in self.confirmed)),
            "findings": self.findings(),
        }
