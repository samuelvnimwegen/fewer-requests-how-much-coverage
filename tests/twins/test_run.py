from pathlib import Path
from typing import Any

from lesstests.http.api import ApiDescription, Operation, Parameter
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import JavaTest, Outcome
from lesstests.twins.plan import Twin, TwinCap, TwinPlan
from lesstests.twins.report import TwinReport
from lesstests.twins.run import TwinStudy
from lesstests.wire.plan import Change, Place, WirePlan

STATUS = Place("query", ("status", 0))
API = ApiDescription([Operation("GET", "/pet/findByStatus", frozenset({Parameter("query", "status")}))], ["/v2"])
TEST = "suite.Api.kept"


def _twin(name: str, value: str, inside: bool | None) -> Twin:
    return Twin(name, 0, "GET /pet/findByStatus", Change(STATUS, value), "edge", "listed", inside)


PLAN = TwinPlan(
    "T",
    None,
    TwinCap(),
    [TEST],
    {TEST: [_twin("0.0", "sold", True), _twin("0.1", "gone", False), _twin("0.2", "pending", True)]},
)


def _exchange(target: str, status: int) -> Exchange:
    return Exchange(
        HttpRequest("GET", target, Headers(), Body()),
        HttpResponse(status, "OK", Headers((("Content-Type", "application/json"),)), Body(b"[]")),
    )


RECORD = RecordedTest(JavaTest.from_id(TEST), Outcome.PASSED, 1.0, [_exchange("/v2/pet/findByStatus?status=a", 200)])


class FakeTrial:
    """Answers twin `0.2` with 200 then 500 and the other twins with a fixed status."""

    def __init__(self, outcome: str = "passed") -> None:
        self.calls: list[tuple[str, list[str]]] = []
        self.outcome = outcome

    def __call__(self, test: str, plan: WirePlan) -> dict[str, Any]:
        self.calls.append((test, [extra.tag for extra in plan.extras]))
        fixed = {"0.0": 200, "0.1": 200, "0.2": 200 if len(self.calls) == 1 else 500}
        extras = [
            {
                "tag": extra.tag,
                "request": {"method": "GET", "target": f"/v2/pet/findByStatus?status={extra.changes[0].value}"}
                | {"headers": [], "body": {"text": ""}},
                "response": {"status": fixed[extra.tag], "reason": "", "headers": [], "body": {"text": ""}},
            }
            for extra in plan.extras
        ]
        exchanges = [exchange.to_dict() for exchange in RECORD.exchanges]
        return {"test": test, "outcome": self.outcome, "seconds": 1.0, "wall": 3.0, "exchanges": exchanges} | {
            "errors": [],
            "wire": {"extras": extras, "missed": []},
        }


def test_two_find_runs_keep_the_stable_twins_and_the_checks_send_only_those(tmp_path: Path) -> None:
    trial = FakeTrial()
    study = TwinStudy(PLAN, [RECORD], tmp_path, checks=2)
    verdicts = study.execute(trial)
    assert [verdict.verdict for verdict in verdicts] == ["stable", "stable", "unstable"]
    assert [names for _, names in trial.calls] == [["0.0", "0.1", "0.2"]] * 2 + [["0.0", "0.1"]] * 2
    assert all(verdict.confirmed for verdict in verdicts[:2])
    assert study.unsafe() == {}

    # A second run of the study finds every file and sends nothing.
    study.execute(trial)
    assert len(trial.calls) == 4


def test_a_carrier_that_changes_its_outcome_drops_all_its_twins(tmp_path: Path) -> None:
    verdicts = TwinStudy(PLAN, [RECORD], tmp_path).execute(FakeTrial("failed"))
    assert {verdict.verdict for verdict in verdicts} == {"carrier changed"}


def test_the_report_counts_cost_stability_findings_and_value_items(tmp_path: Path) -> None:
    recording = Recording(tmp_path / "rec")
    recording.save(RECORD)
    dropped = RecordedTest(
        JavaTest("suite.Api", "dropped"), Outcome.PASSED, 1.0, [_exchange("/v2/pet/findByStatus?status=sold", 200)]
    )
    recording.save(dropped)
    study = TwinStudy(PLAN, [RECORD, dropped], tmp_path / "runs", checks=1)
    study.execute(FakeTrial())
    report = TwinReport(study, recording, API)
    summary = report.summary()
    assert summary["verdicts"] == {"stable": 2, "unstable": 1}
    assert summary["unstable_share"] == round(1 / 3, 4)
    assert summary["cost"] == {
        "extra_requests_per_run": 2,
        "find_runs": 2,
        "find_seconds": 6.0,
        "check_runs": 1,
        "check_seconds": 3.0,
    }
    assert [(row["kind"], row["name"]) for row in summary["findings"]] == [("accepted outside a limit", "0.1")]

    # The dropped test sent `sold`, a twin sent it again, and `gone` is beyond the full suite.
    values = report.coverage(tmp_path / "coverage")["values"]
    assert (values["lost"], values["recovered"], values["beyond"]) == (1, 1, 1)
    assert values["beyond_items"] == [["GET /pet/findByStatus", "query", "status", "gone"]]
