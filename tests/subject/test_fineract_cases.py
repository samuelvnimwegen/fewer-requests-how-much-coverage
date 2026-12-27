import json
from pathlib import Path

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.cases.case import Case, Origin, SentRequest
from lesstests.cases.origins import RunIds
from lesstests.cli import main
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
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
    assert client.origins == {"@2": Origin("id", ("clients", "1", "from the run"))}
    assert loan.origins == {"@2": Origin("id", ("loans", "1", "from the run"))}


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
    assert same.origins["@4"] == Origin("id", ("loans/charges", "1", "from the run"))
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
        "name": Origin("generated", ("charges", "name", "CHARGE_")),
        "password": Origin("credential"),
    }
    (chosen,) = _run(_exchange("POST", "/charges", {"name": "Monthly fee"}))
    assert chosen.origins == {}


def test_client_names_stay_literal_without_a_proven_helper() -> None:
    create, update = _run(
        _exchange("POST", "/clients", {"firstname": "Ann", "lastname": "Lee"}, {"resourceId": 2}),
        _exchange("PUT", "/clients/2", {"firstname": "Ann"}),
    )
    assert set(create.origins) == set()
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
    assert "no known subject ('unknown')" in capsys.readouterr().err


@pytest.mark.parametrize("text", ['{"subject": []}', '{"subject": "fin', "[1]"])
def test_unreadable_facts_fall_back_to_the_default(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    _save(tmp_path / "a", "AAAA", None)
    (tmp_path / "a" / "meta.json").write_text(text, encoding="utf-8")
    main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "a")])
    assert "default origins apply" in capsys.readouterr().err


def test_the_new_recording_gets_the_origins_of_the_original(tmp_path: Path) -> None:
    _save(tmp_path / "a", "AAAA", {"subject": "fineract"})
    _save(tmp_path / "b", "BBBB", {"subject": "petstore"})
    main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "b")])


def _cases(*exchanges: Exchange) -> list:
    origins = FineractOrigins()
    found = []
    for exchange in exchanges:
        sent = _sent(exchange)
        found.append(Case.of(sent, origins.inputs(sent)))
        origins.learn(sent)
    return found


def test_paying_a_loan_charge_resolves_the_charge_under_the_loan() -> None:
    *_, first, second = _cases(
        _exchange("POST", "/charges", {}, {"resourceId": 42}),
        _exchange("POST", "/charges", {}, {"resourceId": 43}),
        _exchange("POST", "/loans/5/charges", {"chargeId": 42}, {"resourceId": 1}),
        _exchange("POST", "/loans/5/charges?command=pay", {"chargeId": 42}),
        _exchange("POST", "/loans/5/charges?command=pay", {"chargeId": 43}),
    )
    assert first != second


def test_repeated_ids_in_one_request_stay_visible() -> None:
    *_, same, two = _cases(
        _exchange("POST", "/roles", {}, {"resourceId": 5}),
        _exchange("POST", "/roles", {}, {"resourceId": 6}),
        _exchange("PUT", "/users/3", {"roles": [5, 5]}),
        _exchange("PUT", "/users/3", {"roles": [5, 6]}),
    )
    assert same != two


def test_payment_types_are_a_kind_of_their_own() -> None:
    *_, first, second = _cases(
        _exchange("POST", "/loans", {}, {"resourceId": 42}),
        _exchange("POST", "/loans", {}, {"resourceId": 43}),
        _exchange("POST", "/loans/1/transactions?command=repayment", {"paymentTypeId": 42}),
        _exchange("POST", "/loans/1/transactions?command=repayment", {"paymentTypeId": 43}),
    )
    assert first != second


def test_returned_words_do_not_erase_fixed_route_segments() -> None:
    *_, accounts, obligees, template = _cases(
        _exchange("GET", "/clients", answer=[{"externalId": "accounts"}, {"externalId": "template"}]),
        _exchange("GET", "/clients/5/accounts"),
        _exchange("GET", "/clients/5/obligeedetails"),
        _exchange("GET", "/loans/template"),
    )
    assert accounts != obligees
    assert template.route == ("", "v1", "loans", "template")


def test_paths_outside_the_api_get_the_default_rule() -> None:
    def raw(method: str, target: str, answer: object = None, status: int = 200) -> Exchange:
        return Exchange(
            HttpRequest(method, target, Headers(), Body(b"")),
            HttpResponse(status, "", Headers(), Body(json.dumps(answer).encode())),
        )

    bare, full = _cases(raw("GET", "/v1/loans/5", status=404), raw("GET", API + "/loans/5", status=404))
    assert bare != full
    *_, loan = _cases(raw("POST", "/fineract-provider/api/v2/loans", {"resourceId": 7}), raw("GET", API + "/loans/7"))
    assert "@2" not in dict(loan.fields) or not isinstance(dict(loan.fields)["@2"], Origin)


def test_chosen_inputs_are_not_taken_for_generated_ones() -> None:
    blank, long = _cases(
        _exchange("POST", "/clients", {"firstname": ""}, status=400),
        _exchange("POST", "/clients", {"firstname": "x" * 101}, status=400),
    )
    assert blank != long
    payroll, archive = _cases(
        _exchange("GET", "/clients?externalId=EXT_PAYROLL"), _exchange("GET", "/clients?externalId=EXT_ARCHIVE")
    )
    assert payroll != archive
    fee, penalty = _cases(
        _exchange("POST", "/charges", {"name": "FEE_A1"}), _exchange("POST", "/charges", {"name": "PENALTY_A1"})
    )
    assert fee != penalty


def test_paged_transaction_reads_issue_ids() -> None:
    *_, read = _run(
        _exchange("GET", "/loans/5/transactions", answer={"pageItems": [{"id": 31}]}),
        _exchange("GET", "/loans/5/transactions/31"),
    )
    assert "@4" in read.origins


def test_group_members_are_clients() -> None:
    *_, group = _run(
        _exchange("POST", "/clients", {}, {"resourceId": 8}),
        _exchange("POST", "/groups", {"clientMembers": [8]}),
    )
    assert group.origins["clientMembers[0]"].detail[0] == "clients"


def test_a_paged_answer_without_rows_is_skipped() -> None:
    _run(_exchange("GET", "/loans/5/transactions", answer={"pageItems": 1}))


def test_external_id_queries_stay_literal() -> None:
    *_, payroll, archive = _cases(
        _exchange("GET", "/clients", answer=[{"externalId": "EXT_PAYROLL"}, {"externalId": "EXT_ARCHIVE"}]),
        _exchange("GET", "/clients?externalId=EXT_PAYROLL"),
        _exchange("GET", "/clients?externalId=EXT_ARCHIVE"),
    )
    assert payroll != archive


def test_ids_from_outside_v1_are_not_known_in_v1() -> None:
    def raw(target: str, answer: object = None) -> Exchange:
        return Exchange(
            HttpRequest("POST" if answer else "GET", target, Headers(), Body(b"")),
            HttpResponse(200, "", Headers(), Body(json.dumps(answer).encode())),
        )

    v2 = "/fineract-provider/api/v2/loans"
    *_, seven, eight = _cases(
        raw(v2, {"resourceId": 7}),
        raw(v2, {"resourceId": 8}),
        raw(API + "/loans/external-id/7"),
        raw(API + "/loans/external-id/8"),
    )
    assert seven != eight


def test_helper_prefixes_count_only_on_a_successful_create() -> None:
    first, second = _cases(
        _exchange("POST", "/charges", {"name": "FEE_x"}, status=400),
        _exchange("POST", "/charges", {"name": "FEE_y"}, status=400),
    )
    assert first != second
