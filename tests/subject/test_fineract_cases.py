import json
from pathlib import Path

import pytest

from lesstests.cases.case import Origin, SentRequest
from lesstests.cases.origins import RunIds
from lesstests.cli import main
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.fineract_cases import FineractOrigins
from lesstests.subject.java import JavaTest, Outcome
from lesstests.subject.subjects import SUBJECTS

API = "/fineract-provider/api/v1"


def _exchange(method: str, path: str, body: object = None, answer: object = None, status: int = 200) -> Exchange:
    data = b"" if body is None else json.dumps(body).encode()
    return Exchange(
        HttpRequest(method, API + path, Headers((("Authorization", "Basic main"),)), Body(data)),
        HttpResponse(status, "", Headers(), Body(json.dumps(answer).encode())),
    )


def _sent(exchange: Exchange) -> SentRequest:
    return SentRequest("org.Test.t", 1, exchange)


def _run(*exchanges: Exchange) -> list:
    origins = FineractOrigins()
    found = []
    for exchange in exchanges:
        sent = _sent(exchange)
        found.append(origins.inputs(sent))
        origins.learn(sent)
    return found


def test_a_client_id_and_a_loan_id_with_the_same_number_stay_apart() -> None:
    *_, client, loan = _run(
        _exchange("POST", "/clients", {"officeId": 1}, {"resourceId": 5}),
        _exchange("POST", "/loans", {"clientId": 5}, {"resourceId": 5}),
        _exchange("GET", "/clients/5"),
        _exchange("GET", "/loans/5"),
    )
    assert client.route == ("", "v1", "clients", "{clients}")
    assert client.origins == {"@2": Origin("id", ("clients", "from the run"))}
    assert loan.origins == {"@2": Origin("id", ("loans", "from the run"))}


def test_a_body_id_of_the_wrong_kind_stays_a_literal() -> None:
    *_, inputs = _run(
        _exchange("POST", "/loans", {}, {"resourceId": 9}),
        _exchange("POST", "/loans", {"clientId": 9, "loanId": 9}),
    )
    assert set(inputs.origins) == {"loanId"}


def test_a_child_id_belongs_to_its_parent() -> None:
    *_, same, other = _run(
        _exchange("POST", "/loans/5/charges", {}, {"resourceId": 3}),
        _exchange("DELETE", "/loans/5/charges/3"),
        _exchange("DELETE", "/loans/6/charges/3"),
    )
    assert same.origins["@4"] == Origin("id", ("loans/charges", "from the run"))
    assert "@4" not in other.origins
    assert other.route == ("", "v1", "loans", "{loans}", "charges", "{charges}")


def test_an_id_of_an_unknown_kind_falls_back_to_the_default() -> None:
    *_, inputs = _run(
        _exchange("POST", "/widgets", {}, {"widgetId": 4}),
        _exchange("PUT", "/widgets/4", {"widgetId": 4}),
    )
    assert inputs.route == ("", "v1", "widgets", "{id}")
    assert set(inputs.origins) == {"@2", "widgetId"}


def test_helper_names_and_credentials_are_marked_but_chosen_values_stay() -> None:
    (inputs,) = _run(
        _exchange("POST", "/charges", {"name": "CHARGE_X1Y2", "amount": 5, "password": "secret", "locale": "en"})
    )
    assert inputs.origins == {
        "name": Origin("generated", ("charges", "name")),
        "password": Origin("credential"),
    }
    (chosen,) = _run(_exchange("POST", "/charges", {"name": "Monthly fee"}))
    assert chosen.origins == {}


def test_generated_client_names_are_marked_only_on_create() -> None:
    create, update = _run(
        _exchange("POST", "/clients", {"firstname": "Ann", "lastname": "Lee"}, {"resourceId": 2}),
        _exchange("PUT", "/clients/2", {"firstname": "Ann"}),
    )
    assert set(create.origins) == {"firstname", "lastname"}
    assert "firstname" not in update.origins


def test_subjects_bring_their_origins() -> None:
    assert SUBJECTS["fineract"].case_origins is FineractOrigins
    assert SUBJECTS["petstore"].case_origins is RunIds


def _save(folder: Path, name: str, meta: dict | None) -> None:
    recording = Recording(folder)
    exchanges = [
        _exchange("POST", "/charges", {"name": f"CHARGE_{name}"}, {"resourceId": 1}),
    ]
    recording.save(RecordedTest(JavaTest("org.ChargeTest", "make"), Outcome.PASSED, 1, exchanges))
    if meta is not None:
        recording.write_meta(meta)


@pytest.mark.parametrize(
    ("meta", "options", "lost"),
    [
        ({"subject": "fineract"}, [], False),
        (None, ["--subject", "fineract"], False),
        (None, [], True),
        ({}, [], True),
        ({"subject": "unknown"}, [], True),
        ({"subject": "petstore"}, [], True),
    ],
)
def test_the_command_picks_the_origins_of_the_subject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], meta: dict | None, options: list[str], lost: bool
) -> None:
    _save(tmp_path / "a", "AAAA", meta)
    _save(tmp_path / "b", "BBBB", meta)
    args = ["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "b"), *options]
    if lost:
        with pytest.raises(SystemExit):
            main(args)
    else:
        main(args)
    assert capsys.readouterr().out.endswith("1 kept, 0 lost, 0 new\n") is not lost


def test_an_unknown_subject_is_named_on_stderr(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _save(tmp_path / "a", "AAAA", {"subject": "unknown"})
    main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "a")])
    assert "unknown subject unknown" in capsys.readouterr().err
