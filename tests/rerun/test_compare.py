import gzip
import json
from pathlib import Path

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.rerun.compare import AnswerFields, Call, NoiseFields, RunComparison, RunDifference
from lesstests.subject.java import JavaTest, Outcome


def _exchange(target: str, status: int = 200, body: object = None, method: str = "GET") -> Exchange:
    data = b"" if body is None else json.dumps(body).encode()
    return Exchange(HttpRequest(method, target, Headers(), Body()), HttpResponse(status, "", Headers(), Body(data)))


def _record(name: str, *exchanges: Exchange, outcome: Outcome = Outcome.PASSED) -> RecordedTest:
    return RecordedTest(JavaTest("s.Api", name), outcome, 1.0, list(exchanges))


def _run(folder: Path, *records: RecordedTest) -> Recording:
    recording = Recording(folder)
    for record in records:
        recording.save(record)
    return recording


def test_a_call_sorts_its_query_pairs_and_keeps_blank_values() -> None:
    first = Call.of(_exchange("/v2/user/login?password=&username=x"))
    second = Call.of(_exchange("/v2/user/login?username=x&password="))
    assert first == second
    assert str(first) == "GET /v2/user/login?password=&username=x 200"


def test_answer_fields_name_every_leaf_and_take_a_body_that_is_not_json_whole() -> None:
    fields = AnswerFields.of(_exchange("/p", body={"id": 1, "tags": [{"name": "a"}], "photos": [], "category": {}}))
    assert fields == {"$.id": "1", "$.tags[0].name": '"a"', "$.photos": "[]", "$.category": "{}"}
    assert AnswerFields.changed(_exchange("/p", body={"ok": True}), _exchange("/p", body={"ok": 1})) == {"$.ok"}
    plain = Exchange(_exchange("/p").request, HttpResponse(200, "", Headers(), Body(b"pong")))
    assert AnswerFields.of(plain) == {"$": b"pong"}
    assert AnswerFields.general("$.tags[12].name") == "$.tags[].name"


def test_answer_fields_unpack_a_gzip_body() -> None:
    headers = Headers((("Content-Encoding", "gzip"),))
    body = Body(gzip.compress(json.dumps({"total": 100}).encode(), mtime=0))
    packed = Exchange(_exchange("/p").request, HttpResponse(200, "", headers, body))
    assert AnswerFields.of(packed) == {"$.total": "100"}


def test_answer_fields_take_a_body_nested_too_deep_whole() -> None:
    deep = b"[" * 3000 + b"]" * 3000
    nested = Exchange(_exchange("/p").request, HttpResponse(200, "", Headers(), Body(deep)))
    assert AnswerFields.of(nested) == {"$": deep}


def test_a_difference_names_the_outcome_the_calls_or_the_changed_fields() -> None:
    base = _record("a", _exchange("/p", body={"id": 1, "name": "x"}), _exchange("/q", body=[1, 2]))
    same = RunDifference.between(base, base)
    assert not same.differs

    fields = RunDifference.between(base, _record("a", _exchange("/p", body={"id": 2}), _exchange("/q", body=[1])))
    assert fields.fields == ["1 $.id", "1 $.name", "2 $[1]"]

    calls = RunDifference.between(base, _record("a", _exchange("/p", 404), outcome=Outcome.FAILED))
    assert calls.outcomes == ("passed", "failed")
    assert calls.calls == (["GET /p 200", "GET /q 200"], ["GET /p 404"])
    assert calls.fields == []


def test_noise_of_the_reference_arm_is_left_out_in_every_list_item() -> None:
    base = _record("a", _exchange("/p", body=[{"id": 1, "date": "t1"}, {"id": 2, "date": "t1"}]))
    other = _record("a", _exchange("/p", body=[{"id": 1, "date": "t2"}, {"id": 3, "date": "t3"}]))
    difference = RunDifference.between(base, other, frozenset({"1 $[].date"}))
    assert difference.fields == ["1 $[1].id"]


def test_noise_in_one_answer_hides_nothing_in_a_later_answer_of_the_test(tmp_path: Path) -> None:
    def login(session: int) -> Exchange:
        return _exchange("/login", body={"message": f"session {session}"})

    first = _record("a", login(1), _exchange("/pet/9", body={"message": "ok"}))
    second = _record("a", login(2), _exchange("/pet/9", body={"message": "ok"}))
    other = _record("a", login(3), _exchange("/pet/9", body={"message": "gone"}))
    reference = _run(tmp_path / "e1", first)
    noise = NoiseFields.between(reference, _run(tmp_path / "e2", second))
    assert noise.of("s.Api.a") == frozenset({"1 $.message"})

    comparison = RunComparison.of(reference, _run(tmp_path / "w", other), noise)
    assert [difference.fields for difference in comparison.differences] == [["2 $.message"]]


def test_the_comparison_counts_each_part_and_the_tests_only_one_run_has(tmp_path: Path) -> None:
    reference = _run(tmp_path / "e1", _record("a", _exchange("/p", body={"at": 1})), _record("b", _exchange("/b")))
    again = _run(tmp_path / "e2", _record("a", _exchange("/p", body={"at": 2})), _record("b", _exchange("/b", 500)))
    noise = NoiseFields.between(reference, again)
    assert noise.of("s.Api.a") == frozenset({"1 $.at"})
    assert [difference.test for difference in noise.unstable] == ["s.Api.b"]

    other = _run(
        tmp_path / "w",
        _record("a", _exchange("/p", body={"at": 3, "extra": True})),
        _record("b", _exchange("/b"), outcome=Outcome.FAILED),
        _record("c"),
    )
    comparison = RunComparison.of(reference, other, noise)
    counts = {
        "tests": 2,
        "differ": 2,
        "outcome": 1,
        "calls": 0,
        "fields": 1,
        "missing": 1,
        "unstable": 1,
        "error_bodies": 0,
    }
    assert comparison.counts() == counts
    assert comparison.differences[0].fields == ["1 $.extra"]
    saved = comparison.to_dict()
    assert saved["missing"] == ["s.Api.c"]
    assert saved["noise"]["fields"] == {"s.Api.a": ["1 $.at"]}


def test_a_test_that_differs_only_in_the_body_of_a_server_error_stands_apart(tmp_path: Path) -> None:
    def runs(folder: str, trace: str, status: int = 500) -> Recording:
        login = _exchange("/login", body={"ok": True})
        return _run(
            tmp_path / folder,
            _record("a", login, _exchange("/p", 500, {"trace": trace})),
            _record("b", login, _exchange("/p", 500, {"trace": trace}), _exchange("/q", body={"n": trace})),
            _record("c", _exchange("/p", status, {"trace": trace})),
        )

    comparison = RunComparison.of(runs("e", "x"), runs("w", "y", 502), NoiseFields())
    assert [difference.test for difference in comparison.error_bodies] == ["s.Api.a"]
    assert [difference.test for difference in comparison.differences] == ["s.Api.b", "s.Api.c"]
    assert comparison.counts()["differ"] == 2
    assert comparison.counts()["fields"] == 1
    assert comparison.counts()["error_bodies"] == 1
    assert comparison.to_dict()["error_bodies"][0]["fields"] == ["2 $.trace"]
