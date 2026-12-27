"""The report of the Boundary values step: values kept, cost, safety, coverage recovered and findings."""

import json
import shutil
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lesstests.api_traffic.request_response import Exchange
from lesstests.boundary.boundary_value_trials import (
    KEPT,
    NOT_APPLIED,
    REFUSED,
    SAME_VALUE,
    BoundaryResult,
    BoundaryStudy,
)
from lesstests.coverage.restcov import Criterion, RestCov, SuiteCoverage
from lesstests.coverage.values import ParameterValues
from lesstests.privacy import write_private
from lesstests.record.restcov_logs import RestCovLogFolder
from lesstests.subject.java import JavaTest


@dataclass(frozen=True, slots=True)
class Recovery:
    """One kind of item: what the kept tests lost of the full suite, and what the reduced suite now reaches.

    `arm` holds the items of the reduced suite with every kept value in place. `any_value` also holds the items of
    every single kept value, since a candidate with several kept values carries only the first one.
    """

    full: frozenset[Any]
    kept: frozenset[Any]
    arm: frozenset[Any]
    any_value: frozenset[Any]

    def counts(self) -> dict[str, int]:
        """Count the items for the report.

        Returns:
            The counts: lost by the kept tests, recovered, beyond the full suite, and no longer reached.
        """
        lost = self.full - self.kept
        return {
            "full": len(self.full),
            "kept": len(self.kept),
            "lost": len(lost),
            "recovered": len(self.arm & lost),
            "recovered_any_value": len(self.any_value & lost),
            "beyond": len(self.arm - self.full),
            "beyond_any_value": len(self.any_value - self.full),
            "dropped": len(self.kept - self.arm),
        }

    def only(self, criterion: Criterion) -> "Recovery":
        """Narrow RESTCov items down to one criterion.

        Returns:
            The same four sets with only the items of that criterion.
        """
        sets = (self.full, self.kept, self.arm, self.any_value)
        return Recovery(*(frozenset(item for item in items if item.criterion is criterion) for items in sets))


class BoundaryReport:
    """Turns a finished run of the step into the numbers and the text of its report."""

    VALUES = "parameter values"

    def __init__(self, study: BoundaryStudy, result: BoundaryResult) -> None:
        """Keep the study and what its run found."""
        self._study = study
        self._result = result

    def _traffic(self) -> tuple[dict[str, list[Exchange]], list[list[Exchange]]]:
        """Gather the traffic of the first final run per test, and of every kept trial.

        Returns:
            Both, in that order.
        """
        final = {test: runs[0].exchanges for test, runs in self._result.finals.items() if runs}
        trials = [trial.run.exchanges for trial in self._result.trials if trial.verdict == KEPT and trial.run]
        return final, trials

    @staticmethod
    def _files(out: Path) -> list[str]:
        return sorted(str(p.relative_to(out)) for name in ("logs", "restcov") for p in (out / name).rglob("*"))

    @classmethod
    def check_output(cls, out: Path) -> None:
        """Protect unrelated files when repeating a report.

        Raises:
            ValueError: If the output contains files that do not belong to the previous report.
        """
        marker = out / ".boundary-files.json"
        names = ("logs", "restcov", "report.md", "boundary.json", "reports", ".boundary-files.json")
        if any((out / name).is_symlink() for name in names):
            raise ValueError("This folder links to another output. Use a fresh boundary folder")
        if marker.is_file():
            if json.loads(marker.read_text()) == cls._files(out):
                return
        elif not any(
            (out / name).exists() or (out / name).is_symlink()
            for name in ("logs", "restcov", "report.md", "boundary.json")
        ):
            return
        raise ValueError("This folder contains another output. Use a fresh boundary folder")

    def coverage(self, suite: SuiteCoverage, restcov: RestCov, out: Path) -> dict[str, Recovery]:
        """Measure the reduced suite with RESTCov and count the tool's own value items next to it.

        Returns:
            The recovery per RESTCov criterion, for all RESTCov items together, and for parameter values.
        """
        study = self._study
        final, trials = self._traffic()
        logs = out / "logs"

        # RESTCov reads every folder below the one it gets. Logs of an earlier report here would count for this arm.
        self.check_output(out)
        for stale in (logs, out / "restcov"):
            if stale.exists():
                shutil.rmtree(stale)
        for test, exchanges in final.items():
            RestCovLogFolder(logs / "final" / test).write(exchanges)
        for number, exchanges in enumerate(trials):
            RestCovLogFolder(logs / "trials" / str(number)).write(exchanges)
        arm = restcov.measure(logs / "final", out / "restcov" / "final").items().items
        every = restcov.measure(logs, out / "restcov" / "any-value").items().items
        write_private(out / ".boundary-files.json", json.dumps(self._files(out)))
        kept = suite.of(JavaTest.from_id(test) for test in study.kept).items
        items = Recovery(suite.full.items, kept, arm, every)
        found = {criterion.value: items.only(criterion) for criterion in Criterion.restcov()}
        found["all RESTCov items"] = items

        meta = study.recording.meta()
        counter = ParameterValues.load(Path(meta["spec"]), meta.get("restcov_base_path"))
        records = study.records
        found[self.VALUES] = Recovery(
            counter.items(exchange for record in records.values() for exchange in record.exchanges).items,
            counter.items(exchange for test in study.kept for exchange in records[test].exchanges).items,
            counter.items(self._flat(final.values())).items,
            counter.items(self._flat([*final.values(), *trials])).items,
        )
        return found

    @staticmethod
    def _flat(groups: Iterable[list[Exchange]]) -> list[Exchange]:
        return [exchange for group in groups for exchange in group]

    def data(self, coverage: dict[str, Recovery]) -> dict[str, Any]:
        """Collect every number of the report.

        Returns:
            JSON friendly data: the arm, the counts, the cost, the unsafe tests, the coverage and the trials.
        """
        study, result = self._study, self._result
        trials = result.trials
        tried = [trial for trial in trials if trial.verdict != SAME_VALUE]
        by_candidate: dict[str, set[str]] = {}
        for trial in tried:
            by_candidate.setdefault(trial.candidate.id, set()).add(trial.verdict)
        finals = [run for runs in result.finals.values() for run in runs]
        changed = [
            sum(bool(row["edits"] or row["carried"]) for row in runs[0].wire.get("changed", []))
            for runs in result.finals.values()
            if runs
        ]
        extras = [len(runs[0].wire.get("extras", [])) for runs in result.finals.values() if runs]
        return {
            "arm": study.options.arm,
            "skipped": study.skipped,
            "recording": str(study.recording.folder),
            "kept_tests": len(study.kept),
            "candidates": {
                "found": len(study.candidates.found),
                "left_out_value_from_an_earlier_answer": study.candidates.from_answers,
                "left_out_no_type": study.candidates.without_type,
                "left_out_past_the_list_cap": study.candidates.past_list_items,
                "tried": len(by_candidate),
                "with_a_kept_value": sum(KEPT in verdicts for verdicts in by_candidate.values()),
            },
            "values": {
                "planned": len(trials),
                "same_as_own_value": len(trials) - len(tried),
                "tried": len(tried),
                "kept": sum(trial.verdict == KEPT for trial in tried),
                "not_applied": sum(trial.verdict == NOT_APPLIED for trial in tried),
                "refused": dict(Counter(trial.reason for trial in tried if trial.verdict == REFUSED)),
                "by_limit": {
                    limit: dict(Counter(trial.verdict for trial in tried if trial.limit == limit))
                    for limit in sorted({trial.limit for trial in tried})
                },
            },
            "cost": {
                "trial_runs": len(tried),
                "trial_seconds": round(sum(trial.wall for trial in tried), 1),
                "final_runs": len(finals),
                "final_seconds": round(sum(run.wall for run in finals), 1),
                "runs_made_now": result.made,
                "changed_requests_per_suite_run": sum(changed),
                "extra_requests_per_suite_run": sum(extras),
            },
            "unsafe_tests": result.unsafe(study.records),
            "coverage": {name: recovery.counts() for name, recovery in coverage.items()},
            "recovered_items": self._recovered(coverage),
            "plans": {test: plan.to_dict() for test, plan in result.plans.items() if plan.edits},
            "trials": [trial.to_dict() for trial in trials],
        }

    def _recovered(self, coverage: dict[str, Recovery]) -> list[list[str]]:
        """List the lost items that at least one kept value reaches again.

        Returns:
            The items as text parts, sorted.
        """
        found: list[list[str]] = []
        for name in ("all RESTCov items", self.VALUES):
            recovery = coverage.get(name)
            if recovery is not None:
                found += [self._parts(item) for item in recovery.any_value & (recovery.full - recovery.kept)]
        return sorted(found)

    @staticmethod
    def markdown(data: dict[str, Any]) -> str:
        """Write the report as text.

        Returns:
            The Markdown.
        """
        candidates, values, cost = data["candidates"], data["values"], data["cost"]
        refused = values["refused"]
        lines = [
            f"# Boundary values: {data['arm']}",
            "",
            f"Recording `{data['recording']}`, {data['kept_tests']} kept tests.",
            "",
            "## Values",
            "",
            f"* Candidates: {candidates['found']} found, {candidates['tried']} tried, "
            f"{candidates['with_a_kept_value']} with a kept value.",
            f"* Left out: {candidates['left_out_value_from_an_earlier_answer']} values an earlier answer held, "
            f"{candidates['left_out_no_type']} without a type, "
            f"{candidates['left_out_past_the_list_cap']} past the cap on list items.",
            *(
                f"* Skipped values at {count} request locations ({why})."
                for why, count in Counter(data["skipped"].values()).items()
            ),
            f"* Values: {values['tried']} tried, {values['kept']} kept, {sum(refused.values())} refused, "
            f"{values['not_applied']} not applied, {values['same_as_own_value']} the same as the test's own value.",
            *(f"* Refused, {reason}: {count}." for reason, count in sorted(refused.items())),
            "",
            "| Limit | Kept | Refused | Not applied |",
            "|---|---|---|---|",
            *(
                f"| {limit} | {row.get(KEPT, 0)} | {row.get(REFUSED, 0)} | {row.get(NOT_APPLIED, 0)} |"
                for limit, row in values["by_limit"].items()
            ),
            "",
            "## Cost",
            "",
            f"* {cost['trial_runs']} test runs and {cost['trial_seconds']} s to find the values.",
            f"* {cost['final_runs']} final test runs in {cost['final_seconds']} s.",
            f"* One run of the reduced suite has {cost['changed_requests_per_suite_run']} changed requests and "
            f"{cost['extra_requests_per_suite_run']} extra requests.",
            "",
            "## Safety",
            "",
            f"{len(data['unsafe_tests'])} of {data['kept_tests']} kept tests differ from Record in a final run.",
            *(f"* `{test}`: {what}" for test, what in sorted(data["unsafe_tests"].items())),
            "",
            "## Coverage",
            "",
            "| Items | Full suite | Kept tests | Lost | Recovered | Recovered by any kept value "
            "| Beyond the full suite | Beyond by any kept value | No longer reached |",
            "|---|---|---|---|---|---|---|---|---|",
            *(
                f"| {name} | {row['full']} | {row['kept']} | {row['lost']} | {row['recovered']} | "
                f"{row['recovered_any_value']} | {row['beyond']} | {row['beyond_any_value']} | {row['dropped']} |"
                for name, row in data["coverage"].items()
            ),
            "",
            "## Findings",
            "",
            "| Finding | Operation | Place | Limit | Own value | Sent value | Status in Record | Status | Verdict "
            "| Trials |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        findings = Counter(
            (
                trial["finding"],
                trial["operation"],
                f"{trial['place']['location']} {'/'.join(map(str, trial['place']['path']))}",
                trial["limit"],
                BoundaryReport._short(trial["own"]),
                BoundaryReport._short(trial["value"]),
                trial["recorded_status"],
                trial["status"],
                trial["verdict"],
            )
            for trial in data["trials"]
            if trial["finding"]
        )
        lines += [f"| {' | '.join(map(str, row))} | {count} |" for row, count in sorted(findings.items(), key=str)]
        return "\n".join(lines) + "\n"

    @staticmethod
    def _parts(item: Any) -> list[str]:
        """Spell a coverage item or a value item as plain text parts.

        Returns:
            The criterion and key, or the four fields of a value item.
        """
        return list(item.to_list()) if hasattr(item, "to_list") else [item.criterion.value, item.key]

    @staticmethod
    def _short(value: Any) -> str:
        """Write a value for a table cell.

        Returns:
            Its text, cut after 30 characters, with table bars taken out.
        """
        text = repr(value).replace("|", "/")
        return f"`{text[:30]}{'...' if len(text) > 30 else ''}`"
