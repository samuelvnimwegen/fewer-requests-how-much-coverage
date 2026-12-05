import gzip
import json
from pathlib import Path

import pytest

from lesstests.cases.case import Case, Inputs, Origin, SentRequest
from lesstests.cases.origins import RunIds
from lesstests.cases.run import LostCases, RecordingCases
from lesstests.cli import main
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recording import RecordedTest, Recording
from lesstests.subject.java import JavaTest, Outcome


def _exchange(
    method: str,
    target: str,
    body: object = None,
    answer: object = None,
    status: int = 200,
    *,
    user: str | None = "Basic main",
    date: str = "Sat, 05 Dec 2026 09:00:00 GMT",
) -> Exchange:
    headers = Headers((("Authorization", user),)) if user else Headers()
    data = b"" if body is None else json.dumps(body).encode()
    return Exchange(
        HttpRequest(method, target, headers, Body(data)),
        HttpResponse(status, "", Headers((("Date", date),)), Body(json.dumps(answer).encode())),
    )


def _recording(folder: Path, *tests: tuple[str, list[Exchange]]) -> Recording:
    recording = Recording(folder)
    for name, exchanges in tests:
        recording.save(RecordedTest(JavaTest("api.PetTest", name), Outcome.PASSED, 1, exchanges))
    return recording


def _sent(exchange: Exchange) -> SentRequest:
    return SentRequest("api.PetTest.a", 1, exchange)


def test_fields_keep_array_order_query_repeats_and_extra_commands() -> None:
    sent = _sent(_exchange("PUT", "/pets/5?command=a&command=b&tag=y&tag=x&size=", {"rows": [{"x": 2}, {"x": 1}]}))
    assert list(sent.fields()) == [
        ("rows[0].x", 2),
        ("rows[1].x", 1),
        ("?command[1]", "b"),
        ("?size", ""),
        ("?tag[0]", "y"),
        ("?tag[1]", "x"),
    ]
    assert sent.command == "a"


def test_odd_keys_empty_containers_and_binary_bodies_stay_apart() -> None:
    sent = _sent(_exchange("POST", "/pets", {"a b": [], "c": {}}))
    assert list(sent.fields()) == [('["a b"]', []), ("c", {})]
    raw = Exchange(
        HttpRequest("POST", "/upload", Headers(), Body(b"\x00\x01")),
        HttpResponse(200, "", Headers(), Body(b"")),
    )
    assert next(_sent(raw).fields())[1].startswith("sha256:")


def test_a_gzip_body_is_read_as_json() -> None:
    exchange = Exchange(
        HttpRequest("POST", "/pets", Headers((("Content-Encoding", "gzip"),)), Body(gzip.compress(b'{"a": 1}'))),
        HttpResponse(200, "", Headers(), Body(b"")),
    )
    assert list(_sent(exchange).fields()) == [("a", 1)]


def test_equal_numbers_meet_but_strings_and_origins_do_not() -> None:
    sent = _sent(_exchange("POST", "/pets"))
    whole = Case.of(sent, Inputs(("pets",), [("price", 100)]))
    assert whole == Case.of(sent, Inputs(("pets",), [("price", 100.0)]))
    assert whole != Case.of(sent, Inputs(("pets",), [("price", "100")]))
    origin = Case.of(sent, Inputs(("pets",), [("price", 1)], {"price": Origin("clock day", ("+1",))}))
    assert origin.fields == (("price", "<clock day +1>"),)
    assert origin.line == "POST /pets -> 200 price=<clock day +1>"


def test_an_id_from_an_earlier_answer_is_made_by_the_run() -> None:
    ids = RunIds()
    create = _sent(_exchange("POST", "/pets", {"name": "Rex"}, {"resourceId": 7, "rows": [{"id": "x1"}]}))
    assert ids.inputs(create).origins == {}
    ids.learn(create)
    read = ids.inputs(_sent(_exchange("PUT", "/pets/7/tags/x1?ownerId=7&count=7", {"petId": 7, "age": 7})))
    assert read.route == ("pets", "{id}", "tags", "{id}")
    assert set(read.origins) == {"@1", "@3", "?ownerId", "petId"}
    assert dict(read.fields)["age"] == 7


def test_a_failed_answer_issues_no_id() -> None:
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/pets", answer={"id": 9}, status=400)))
    ids.learn(_sent(_exchange("POST", "/pets", answer={"id": True, "ownerId": ""})))
    assert ids.issued == set()


def test_two_runs_with_other_server_ids_send_the_same_cases(tmp_path: Path) -> None:
    first = _recording(
        tmp_path / "a",
        ("make", [_exchange("POST", "/pets", {"name": "Rex"}, {"id": 3}), _exchange("GET", "/pets/3")]),
    )
    second = _recording(
        tmp_path / "b",
        ("make", [_exchange("POST", "/pets", {"name": "Rex"}, {"id": 8}), _exchange("GET", "/pets/8")]),
    )
    report = LostCases(RecordingCases.read(first), RecordingCases.read(second))
    assert report.lost == []
    assert report.summary() == "2 original cases, 2 kept, 0 lost, 0 new"


def test_tests_are_read_in_the_order_they_ran(tmp_path: Path) -> None:
    recording = _recording(
        tmp_path / "a",
        ("a_reads", [_exchange("GET", "/pets/4", date="Sat, 05 Dec 2026 09:00:09 GMT")]),
        ("b_makes", [_exchange("POST", "/pets", answer={"id": 4}, date="Sat, 05 Dec 2026 09:00:01 GMT")]),
    )
    read = RecordingCases.read(recording)
    assert {case.route for case in read.by_test["api.PetTest.a_reads"]} == {("pets", "{id}")}


def test_lost_lines_name_the_changed_inputs_and_the_test(tmp_path: Path) -> None:
    original = _recording(
        tmp_path / "a",
        ("make", [_exchange("POST", "/pets", {"name": "Rex", "age": 2}), _exchange("DELETE", "/pets/1", status=404)]),
        ("other", [_exchange("GET", "/pets", user="Basic other"), _exchange("GET", "/pets", user=None)]),
    )
    new = _recording(tmp_path / "b", ("make", [_exchange("POST", "/pets", {"name": "Rex", "age": 3})]))
    report = LostCases(RecordingCases.read(original), RecordingCases.read(new))
    assert report.lines() == [
        "DELETE /pets/1 -> 404  [PetTest.make #2]",
        'GET /pets -> 200 $user="another user"  [PetTest.other #1]',
        'GET /pets -> 200 $user="no user"  [PetTest.other #2]',
        "POST /pets -> 200 age=2 [new sends 3]  [PetTest.make #1]",
    ]
    assert report.summary() == "4 original cases, 0 kept, 4 lost, 1 new"


def test_the_command_exits_with_one_when_a_case_is_lost(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _recording(tmp_path / "a", ("make", [_exchange("POST", "/pets", {"name": "Rex"})]))
    _recording(tmp_path / "b", ("make", [_exchange("POST", "/pets", {"name": "Max"})]))
    main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "a")])
    assert capsys.readouterr().out == "1 original cases, 1 kept, 0 lost, 0 new\n"
    with pytest.raises(SystemExit) as stopped:
        main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "b")])
    assert stopped.value.code == 1
    assert 'name="Rex" [new sends "Max"]' in capsys.readouterr().out


def test_an_id_field_inside_an_array_is_found_by_its_own_name() -> None:
    assert [RunIds.key_of(path) for path in ("rows[0].ownerId", "?ownerId", "ids[2]", "a[1].b[0]")] == [
        "ownerId",
        "ownerId",
        "ids",
        "b",
    ]
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/tags", answer={"resourceId": 15})))
    sent = _sent(_exchange("POST", "/groups", {"tags": [{"tagId": 15, "rank": 15}]}))
    assert set(ids.inputs(sent).origins) == {"tags[0].tagId"}
