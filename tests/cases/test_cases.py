import gzip
import json
import os
from pathlib import Path

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.cases.case import Case, Inputs, Origin, SentRequest
from lesstests.cases.origins import RunIds
from lesstests.cases.run import LostCases, RecordingCases
from lesstests.cli import main
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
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
    assert [(path, value) for path, _, value in sent.fields()] == [
        ("rows[0].x", 2),
        ("rows[1].x", 1),
        ("?command#1", "b"),
        ("?size", ""),
        ("?tag#0", "y"),
        ("?tag#1", "x"),
    ]
    assert sent.command == "a"


def test_odd_keys_empty_containers_and_binary_bodies_stay_apart() -> None:
    sent = _sent(_exchange("POST", "/pets", {"a b": [], "c": {}}))
    assert list(sent.fields()) == [('["a b"]', "a b", []), ("c", "c", {})]
    raw = Exchange(
        HttpRequest("POST", "/upload", Headers(), Body(b"\x00\x01")),
        HttpResponse(200, "", Headers(), Body(b"")),
    )
    assert str(next(_sent(raw).fields())[2]).startswith("sha256:")


def test_a_gzip_body_is_read_as_json() -> None:
    exchange = Exchange(
        HttpRequest("POST", "/pets", Headers((("Content-Encoding", "gzip"),)), Body(gzip.compress(b'{"a": 1}'))),
        HttpResponse(200, "", Headers(), Body(b"")),
    )
    assert list(_sent(exchange).fields()) == [("a", "a", 1)]


def test_equal_numbers_meet_but_strings_and_origins_do_not() -> None:
    sent = _sent(_exchange("POST", "/pets"))
    whole = Case.of(sent, Inputs(("", "pets"), [("price", 100)]))
    assert whole == Case.of(sent, Inputs(("", "pets"), [("price", 100.0)]))
    assert whole != Case.of(sent, Inputs(("", "pets"), [("price", "100")]))
    origin = Case.of(sent, Inputs(("", "pets"), [("price", 1)], {"price": Origin("clock day", ("+1",))}))
    assert origin.fields == (("price", Origin("clock day", ("+1",))),)
    assert origin.line == "POST /pets -> 200 price=<clock day +1>"


def test_an_id_from_an_earlier_answer_is_made_by_the_run() -> None:
    ids = RunIds()
    create = _sent(_exchange("POST", "/pets", {"name": "Rex"}, {"resourceId": 7, "rows": [{"id": "x1"}]}))
    assert ids.inputs(create).origins == {}
    ids.learn(create)
    read = ids.inputs(_sent(_exchange("PUT", "/pets/7/tags/x1?ownerId=7&count=7", {"petId": 7, "age": 7})))
    assert read.route == ("", "pets", "{id}", "tags", "{id}")
    assert set(read.origins) == {"@2", "@4", "?ownerId", "petId"}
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
    assert {case.route for case in read.by_test["api.PetTest.a_reads"]} == {("", "pets", "{id}")}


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


def test_lost_logins_hide_only_the_values_and_stay_apart(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    logins = [
        ("known", [_exchange("GET", "/login?limit=5&password=first-pw&username=rex")]),
        ("a", [_exchange("GET", "/login?password=&username=")]),
        ("nested", [_exchange("POST", "/login", {"age": 2, "password": "second-pw", "pet": "max"})]),
        ("deep", [_exchange("POST", "/keys", {"token": {"value": "third-pw"}, "zone": "west"})]),
        ("address", [_exchange("GET", "/hook?to=http://bob:fourth-pw@host/&user=kim")]),
    ]
    _recording(tmp_path / "a", *logins)
    _recording(tmp_path / "b", ("near", [_exchange("GET", "/login?limit=6&password=fifth-pw&username=ann")]))
    with pytest.raises(SystemExit):
        main(["cases", "--original", str(tmp_path / "a"), "--new", str(tmp_path / "b")])
    assert capsys.readouterr().out.splitlines()[:-1] == [
        "GET /hook -> 200 ?to=(hidden) ?user=(hidden)  [PetTest.address #1]",
        'GET /login -> 200 ?limit="5" [new sends "6"], ?password=(hidden), ?username=(hidden)  [PetTest.known #1]',
        'GET /login -> 200 ?limit=<absent> [new sends "6"], ?password=(hidden), ?username=(hidden)  [PetTest.a #1]',
        'POST /keys -> 200 token.value=(hidden) zone="west"  [PetTest.deep #1]',
        "POST /login -> 200 age=2 password=(hidden) (hidden)  [PetTest.nested #1]",
    ]


def test_an_id_field_inside_an_array_is_found_by_its_own_name() -> None:
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/tags", answer={"resourceId": 15})))
    sent = _sent(_exchange("POST", "/groups?amount.id=15&ownerId=15", {"tags": [{"tagId": 15, "rank": 15}]}))
    assert set(ids.inputs(sent).origins) == {"tags[0].tagId", "?ownerId"}


def _lines(tmp_path: Path, original: list[Exchange], new: list[Exchange]) -> list[str]:
    report = LostCases(
        RecordingCases.read(_recording(tmp_path / "a", ("t", original))),
        RecordingCases.read(_recording(tmp_path / "b", ("t", new))),
    )
    return [*report.lines(), report.summary()]


def test_a_tie_between_closest_cases_with_an_absent_field_does_not_break(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path,
        [_exchange("POST", "/pets", {"x": 1, "y": 0})],
        [_exchange("POST", "/pets", {"x": 2, "y": 0}), _exchange("POST", "/pets", {"y": 0})],
    )
    assert lines[0] == "POST /pets -> 200 x=1 [new sends 2]  [PetTest.t #1]"


def test_the_command_refuses_a_path_that_is_no_recording(tmp_path: Path) -> None:
    (tmp_path / "empty" / "tests").mkdir(parents=True)
    with pytest.raises(SystemExit, match="is no recording"):
        main(["cases", "--original", str(tmp_path / "nothing"), "--new", str(tmp_path / "empty")])
    main(["cases", "--original", str(tmp_path / "empty"), "--new", str(tmp_path / "empty")])


def test_order_falls_back_to_the_save_time_and_mixes_date_forms(tmp_path: Path) -> None:
    recording = _recording(
        tmp_path / "a",
        ("z_create", [_exchange("POST", "/pets", answer={"id": 4}, date="Sat, 05 Dec 2026 09:00:01 -0000")]),
        ("a_read", [_exchange("GET", "/pets/4", date="Sat, 05 Dec 2026 09:00:01 GMT")]),
    )
    read = RecordingCases.read(recording)
    assert {case.route for case in read.by_test["api.PetTest.a_read"]} == {("", "pets", "{id}")}


def test_null_bodies_meet_and_stay_apart_from_raw_bytes(tmp_path: Path) -> None:
    def raw(data: bytes, gzipped: bool = False) -> Exchange:
        headers = Headers((("Content-Encoding", "gzip"),)) if gzipped else Headers()
        return Exchange(
            HttpRequest("POST", "/pets", headers, Body(gzip.compress(data) if gzipped else data)),
            HttpResponse(200, "", Headers(), Body(b"")),
        )

    lines = _lines(tmp_path, [raw(b"null"), raw(b"nul")], [raw(b" null "), raw(b"null", gzipped=True)])
    assert lines[-1] == "2 original cases, 1 kept, 1 lost, 0 new"


def test_numbers_are_exact_and_whole_decimals_are_ids(tmp_path: Path) -> None:
    big = '{"a": 9007199254740993, "b": 9007199254740992.0}'
    same = '{"a": 9007199254740993.0, "b": 9007199254740992}'
    other = '{"a": 9007199254740992.0, "b": 9007199254740992}'

    def post(text: str) -> Exchange:
        return Exchange(
            HttpRequest("POST", "/n", Headers(), Body(text.encode())), HttpResponse(200, "", Headers(), Body(b""))
        )

    assert _lines(tmp_path / "1", [post(big)], [post(same)])[-1] == "1 original cases, 1 kept, 0 lost, 0 new"
    assert _lines(tmp_path / "2", [post(big)], [post(other)])[-1] == "1 original cases, 0 kept, 1 lost, 1 new"
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/pets", answer={"id": 7.0})))
    assert ids.inputs(_sent(_exchange("GET", "/pets/7"))).route == ("", "pets", "{id}")


def test_query_names_and_positions_stay_apart_and_print_on_one_line(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path,
        [_exchange("GET", "/pets?tag=x&tag=y"), _exchange("GET", "/pets?foo%0Abar=x")],
        [_exchange("GET", "/pets?tag%5B0%5D=x&tag%5B1%5D=y")],
    )
    assert lines[-1] == "2 original cases, 0 kept, 2 lost, 1 new"
    assert all("\n" not in line or "\n" in line.split("\n")[0] for line in lines)
    assert '?"foo\\nbar"=' in "\n".join(lines)


def test_odd_keys_count_as_ids_by_their_own_name() -> None:
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/pets", answer={"id": 7})))
    assert set(ids.inputs(_sent(_exchange("POST", "/x", {"pet-ID": 7}))).origins) == {'["pet-ID"]'}


def test_empty_and_undecodable_path_segments_stay_apart(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path,
        [_exchange("GET", "/pets/a"), _exchange("GET", "/pets/%FF")],
        [_exchange("GET", "/pets//a"), _exchange("GET", "/pets/%FE")],
    )
    assert lines[-1] == "2 original cases, 0 kept, 2 lost, 2 new"


def test_origins_with_the_same_text_stay_apart() -> None:
    sent = _sent(_exchange("POST", "/pets"))
    one = Case.of(sent, Inputs((), [("d", 1)], {"d": Origin("clock day", ("1",))}))
    two = Case.of(sent, Inputs((), [("d", 1)], {"d": Origin("clock", ("day 1",))}))
    assert one.line == two.line
    assert one != two


def test_users_are_marked_by_role(tmp_path: Path) -> None:
    original = [
        _exchange("GET", "/a", user=None),
        _exchange("GET", "/b"),
        _exchange("GET", "/c", user="Basic other"),
        _exchange("GET", "/d", user="<redacted>"),
    ]
    lines = _lines(tmp_path, original, [_exchange("GET", "/a"), _exchange("GET", "/b", user="Basic else")])
    assert lines[:4] == [
        'GET /a -> 200 $user="no user" [new sends <absent>]  [PetTest.t #1]',
        'GET /b -> 200 $user=<absent> [new sends "another user"]  [PetTest.t #2]',
        'GET /c -> 200 $user="another user"  [PetTest.t #3]',
        'GET /d -> 200 $user="unknown user"  [PetTest.t #4]',
    ]


def test_a_repeated_id_in_one_request_stays_visible() -> None:
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/pets", answer=[{"id": 7}, {"id": 8}])))
    same = Case.of(
        _sent(_exchange("GET", "/pets/7/friends/7")), ids.inputs(_sent(_exchange("GET", "/pets/7/friends/7")))
    )
    other = Case.of(
        _sent(_exchange("GET", "/pets/7/friends/8")), ids.inputs(_sent(_exchange("GET", "/pets/7/friends/8")))
    )
    assert same != other
    assert "<id 2 from the run>" in other.line


def test_a_test_without_a_date_uses_its_save_time(tmp_path: Path) -> None:
    folder = tmp_path / "a"
    _recording(folder, ("make", [_exchange("POST", "/pets", answer={"id": 7}, date="")]))

    os.utime(folder / "tests" / "api.PetTest.make.json", ns=(10**18, 10**18))
    _recording(folder, ("read", [_exchange("GET", "/pets/7", date="Sat, 05 Dec 2026 09:00:01 GMT")]))
    read = RecordingCases.read(Recording(folder))
    assert {case.route for case in read.by_test["api.PetTest.read"]} == {("", "pets", "{id}")}


def test_an_unreadable_date_counts_as_missing() -> None:
    assert _sent(_exchange("GET", "/a", date="Sat, 05 Dec 10000 09:00:01 GMT")).when is None


def test_odd_strings_print_on_one_ascii_line(tmp_path: Path) -> None:
    lines = _lines(tmp_path, [_exchange("POST", "/a", {"x": "\ud800", "y": "a b"})], [])
    assert lines[0].isascii()
    assert len(lines) == 2


def test_undecodable_query_bytes_stay_apart(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path, [_exchange("GET", "/a?tag=%FF"), _exchange("GET", "/a?%FF=x")], [_exchange("GET", "/a?tag=%FE")]
    )
    assert lines[-1] == "2 original cases, 0 kept, 2 lost, 1 new"
    assert all(line.isascii() for line in lines)


def test_numbers_keep_every_digit_and_huge_ones_do_not_break(tmp_path: Path) -> None:
    def post(text: str) -> Exchange:
        return Exchange(
            HttpRequest("POST", "/n", Headers(), Body(text.encode())), HttpResponse(200, "", Headers(), Body(b""))
        )

    fine = '{"a": 0.12345678901234567890123456781}'
    assert _lines(tmp_path / "1", [post(fine)], [post(fine.replace("781", "782"))])[-1].endswith("1 lost, 1 new")
    digits = "7" * 4301
    huge = [post(f'{{"a": {digits}, "b": 1e5000}}')]
    assert _lines(tmp_path / "2", huge, [post(f'{{ "a" : {digits} , "b": 10e4999 }}')])[-1].endswith("0 lost, 0 new")
    ids = RunIds()
    ids.learn(_sent(_exchange("POST", "/pets", answer={"id": 1})))
    ids.learn(_sent(_exchange("POST", "/pets", answer={"id": 1})))


def test_leading_empty_segments_and_a_star_target_stay_as_sent(tmp_path: Path) -> None:
    lines = _lines(tmp_path, [_exchange("GET", "/a"), _exchange("OPTIONS", "*")], [_exchange("GET", "///a")])
    assert lines[:2] == ["GET /a -> 200  [PetTest.t #1]", "OPTIONS * -> 200  [PetTest.t #2]"]


def test_deeply_nested_bodies_are_read(tmp_path: Path) -> None:
    deep: object = 1
    for _ in range(1500):
        deep = [deep]
    sent = _sent(_exchange("POST", "/a", {"x": deep}))
    assert list(sent.fields()) == [("x" + "[0]" * 1500, "x", 1)]


def test_a_huge_issued_id_does_not_break_learning() -> None:
    ids = RunIds()
    answer = Exchange(
        HttpRequest("POST", "/pets", Headers(), Body(b"")),
        HttpResponse(200, "", Headers(), Body(b'{"id": 1e5000, "ownerId": 12.0}')),
    )
    ids.learn(_sent(answer))
    assert ids.issued == {"1e5000", "12"}
