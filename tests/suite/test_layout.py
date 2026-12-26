import gzip
import json
from pathlib import Path

import pytest

from lesstests.suite.layout import Call, SuiteRecording


def _recording() -> SuiteRecording:
    calls = [
        Call("t.py::a", "PUT", "/things/one?dry%20run=&limit=2", 201, json.dumps({"name": "x"}).encode(), b'{"id": 1}'),
        Call("t.py::b", "GET", "/things/a%20b", 404, b"", gzip.compress(b'{"error": "none"}')),
    ]
    return SuiteRecording(["t.py::a", "t.py::b", "t.py::c"], {"t.py::a": "passed", "t.py::b": "failed"}, calls, 3)


def test_a_saved_recording_reads_back_the_same(tmp_path: Path) -> None:
    """Requirement: The layout survives a round trip through its file, bodies and counts included."""
    recording = _recording()
    recording.save(tmp_path / "new" / "run" / "suite.jsonl")
    again = SuiteRecording.load(tmp_path / "new" / "run" / "suite.jsonl")
    assert (again.tests, again.outcomes, again.calls, again.unowned) == (
        recording.tests,
        recording.outcomes,
        recording.calls,
        3,
    )


def test_requests_are_grouped_per_test_in_arrival_order() -> None:
    """Requirement: Every listed test has its calls, also a test that sent nothing."""
    recording = _recording()
    assert [call.status for call in recording.by_test["t.py::a"]] == [201]
    assert recording.by_test["t.py::c"] == []
    assert recording.requests == {"t.py::a": 1, "t.py::b": 1}


def test_only_a_passed_test_counts_as_passed() -> None:
    """Requirement: A failed test and a test with no outcome did not pass."""
    recording = _recording()
    assert [recording.passed(test) for test in recording.tests] == [True, False, False]


def test_a_call_decodes_its_path_query_and_bodies() -> None:
    """Requirement: The path is decoded, empty query values stay and a gzip body is opened."""
    first, second = _recording().calls
    assert second.path == "/things/a b"
    assert first.query == [("dry run", ""), ("limit", "2")]
    assert first.request_json == {"name": "x"}
    assert second.answer_json == {"error": "none"}
    assert second.exchange.response.body.data == b'{"error": "none"}'


def test_a_body_that_is_no_json_reads_as_none() -> None:
    """Requirement: Text, an empty body and broken gzip never stop the reader."""
    call = Call("t", "GET", "/", 200, b"plain text", b"\x1f\x8bbroken")
    assert call.request_json is None
    assert call.answer_json is None
    assert Call("t", "GET", "/", 204).answer_json is None


def test_the_file_holds_no_header_field(tmp_path: Path) -> None:
    """Requirement: The layout has no place for a header, so no authorization value can enter it."""
    _recording().save(tmp_path / "suite.jsonl")
    rows = [json.loads(line) for line in (tmp_path / "suite.jsonl").read_text().splitlines()]
    assert set(rows[1]) == {"test", "method", "target", "status", "request_body", "answer_body"}


def test_a_request_of_an_unlisted_test_stops_the_load(tmp_path: Path) -> None:
    """Requirement: A request names a test of the head, so a wrong join can not pass unseen."""
    path = tmp_path / "suite.jsonl"
    SuiteRecording(["a"], {"a": "passed"}, [Call("b", "GET", "/", 200)]).save(path)
    with pytest.raises(ValueError, match="does not list"):
        SuiteRecording.load(path)


def test_an_empty_file_stops_the_load(tmp_path: Path) -> None:
    """Requirement: A file with no head line is refused."""
    (tmp_path / "suite.jsonl").write_text("\n")
    with pytest.raises(ValueError, match="no head line"):
        SuiteRecording.load(tmp_path / "suite.jsonl")


def test_a_repeated_test_in_the_head_cannot_count_twice(tmp_path: Path) -> None:
    path = tmp_path / "suite.jsonl"
    path.write_text(json.dumps({"tests": ["a", "a"], "outcomes": {"a": "passed"}}))
    with pytest.raises(ValueError, match="duplicate"):
        SuiteRecording.load(path)


@pytest.mark.parametrize("test", ["", " ", "a\nb", "a\r", "a\u2028b"])
def test_a_test_id_must_fit_on_one_line(tmp_path: Path, test: str) -> None:
    path = tmp_path / "suite.jsonl"
    path.write_text(json.dumps({"tests": [test], "outcomes": {test: "passed"}}))
    with pytest.raises(ValueError, match="one line"):
        SuiteRecording.load(path)


@pytest.mark.parametrize("field", ["request_body", "answer_body"])
def test_a_broken_body_cannot_silently_lose_its_fields(field: str) -> None:
    row = Call("a", "POST", "/", 201).to_dict()
    row[field] = "!!"
    with pytest.raises(ValueError, match="base64"):
        Call.from_dict(row)


def test_a_wrapped_base64_body_still_loads() -> None:
    row = Call("a", "POST", "/", 201).to_dict()
    row["request_body"] = "eyJh\r\nIjoxfQ=="
    assert Call.from_dict(row).request_json == {"a": 1}


def test_reduce_refuses_a_recording_cut_after_a_complete_request(tmp_path: Path) -> None:
    from lesstests import cli

    path = tmp_path / "suite.jsonl"
    _recording().save(path)
    path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["reduce", "--recording", str(path), "--out", str(tmp_path / "pick")])
    assert stopped.value.code == 2
    assert not (tmp_path / "pick").exists()


@pytest.mark.parametrize("count", [None, -1, True, 1.0, "1", 0, 2])
def test_request_count_must_match_the_complete_rows(tmp_path: Path, count: object) -> None:
    path = tmp_path / "suite.jsonl"
    _recording().save(path)
    head, first, _ = path.read_text().splitlines()
    path.write_text(json.dumps({**json.loads(head), "request_count": count}) + "\n" + first + "\n")
    with pytest.raises(ValueError, match="request_count"):
        SuiteRecording.load(path)


def test_old_recordings_can_still_omit_the_count(tmp_path: Path) -> None:
    path = tmp_path / "suite.jsonl"
    _recording().save(path)
    head, *calls = path.read_text().splitlines()
    raw = json.loads(head)
    assert raw.pop("request_count") == len(calls) == 2
    path.write_text("\n\n".join([json.dumps(raw), *calls]))
    assert len(SuiteRecording.load(path).calls) == 2


def test_an_empty_recording_has_zero_request_rows(tmp_path: Path) -> None:
    path = tmp_path / "suite.jsonl"
    SuiteRecording([], {}, [], unowned=5).save(path)
    assert json.loads(path.read_text())["request_count"] == 0
    assert SuiteRecording.load(path).unowned == 5
