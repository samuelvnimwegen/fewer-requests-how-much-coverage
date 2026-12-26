import base64
import json
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.suite.har import HarImport
from lesstests.suite.layout import Call, SuiteRecording


def _entry(page: str, status: int = 200) -> dict[str, Any]:
    return {
        "pageref": page,
        "request": {
            "url": "https://api.example/pets%20here?q=1&q=two%20words#ignored",
            "method": "GET",
            "headers": [{"name": "Something", "value": "omitted"}],
        },
        "response": {"status": status, "content": {"text": '{"name":"Rex"}'}},
    }


def _write(tmp_path: Path, pages: list[Any], entries: list[Any]) -> Path:
    path = tmp_path / "test.har"
    path.write_text(json.dumps({"log": {"pages": [{"id": name} for name in pages], "entries": entries}}))
    return path


def test_import_and_reduce_keep_page_ids_and_only_the_http_exchange(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    create = _entry("create", 201)
    create["request"].update(method="POST", url="http://localhost", postData={"text": '{"pet":"café"}'})
    answer = base64.b64encode(b'{"id":1}').decode()
    create["response"]["content"] = {"encoding": "base64", "text": answer[:4] + "\n" + answer[4:]}
    source = _write(tmp_path, ["read", "create", "no calls"], [create, _entry("read"), _entry("create")])
    cli.main(["har", "--har", str(source), "--out", str(tmp_path)])
    assert "3 pages, 3 answered requests" in capsys.readouterr().out
    path = tmp_path / "suite.jsonl"
    recording = SuiteRecording.load(path)
    assert recording.tests == ["read", "create", "no calls"]
    assert recording.outcomes == {"read": "passed", "create": "passed", "no calls": "skipped"}
    assert recording.calls == [
        Call("create", "POST", "/", 201, '{"pet":"café"}'.encode(), b'{"id":1}'),
        Call("read", "GET", "/pets%20here?q=1&q=two%20words", 200, b"", b'{"name":"Rex"}'),
        Call("create", "GET", "/pets%20here?q=1&q=two%20words", 200, b"", b'{"name":"Rex"}'),
    ]
    assert "omitted" not in path.read_text()
    cli.main(["reduce", "--recording", str(path), "--out", str(tmp_path)])
    assert (tmp_path / "cover.txt").read_text() == "create\n"


def test_an_http_error_is_an_answer_but_a_missing_answer_fails_the_whole_page(tmp_path: Path) -> None:
    entries = [_entry("expected", 404), _entry("lost", 0), _entry("lost"), _entry("drop", -1)]
    capture = HarImport()
    recording = capture.read(_write(tmp_path, ["expected", "lost", "drop"], entries))
    assert recording.outcomes == {"expected": "passed", "lost": "failed", "drop": "failed"}
    assert capture.unanswered == 2
    assert recording.unanswered == 2
    assert [call.status for call in recording.calls] == [404, None, 200, None]


def test_an_export_with_omitted_bodies_keeps_the_calls_and_reports_the_gap(tmp_path: Path) -> None:
    entry = _entry("a")
    entry["request"].update(method="POST", postData={"params": [{"name": "foo"}]})
    entry["response"]["content"] = {"size": 20}
    capture = HarImport()
    recording = capture.read(_write(tmp_path, ["a"], [entry]))
    assert capture.missing == 2
    assert recording.calls[0].request_body == recording.calls[0].answer_body == b""


@pytest.mark.parametrize(
    ("pages", "entries", "message"),
    [
        ([], [_entry("a")], "log.pages"),
        (["a"], [], "log.entries"),
        (["a", "a"], [_entry("a")], "unique"),
        (["a\nb"], [_entry("a\nb")], "one line"),
        ([None], [_entry("a")], "nonempty"),
        (["a"], [_entry("unknown")], "pageref"),
        (["a"], [_entry("a"), {}], "pageref"),
        (["a"], [{"pageref": "a"}], "request and response"),
        (["a"], [_entry("a", 900)], "status"),
        (["a"], [dict(_entry("a"), request={"url": "file:///example", "method": "GET"})], "HTTP"),
    ],
)
def test_invalid_or_unowned_entries_never_produce_a_partial_recording(
    tmp_path: Path, pages: list[Any], entries: list[Any], message: str
) -> None:
    path = _write(tmp_path, pages, entries)
    with pytest.raises(SystemExit, match=message):
        cli.main(["har", "--har", str(path), "--out", str(tmp_path)])
    assert not (tmp_path / "suite.jsonl").exists()


@pytest.mark.parametrize("encoding", ["base64", "unknown"])
def test_corrupt_content_is_refused(tmp_path: Path, encoding: str) -> None:
    entry = _entry("a")
    entry["response"]["content"] = {"encoding": encoding, "text": "%%"}
    with pytest.raises(ValueError):
        HarImport().read(_write(tmp_path, ["a"], [entry]))


def test_an_interim_status_cannot_make_a_page_pass(tmp_path: Path) -> None:
    capture = HarImport()
    entries = [_entry("a", 100), _entry("b", 103), _entry("b", 200)]
    recording = capture.read(_write(tmp_path, ["a", "b"], entries))
    assert recording.outcomes == {"a": "failed", "b": "failed"}
    assert capture.unanswered == 2
    assert [call.status for call in recording.calls] == [None, None, 200]


def test_empty_text_with_a_positive_content_size_counts_as_missing(tmp_path: Path) -> None:
    capture = HarImport()
    entry = _entry("a")
    entry["response"]["content"] = {"text": "", "size": 20}
    entry["request"].update(method="POST", postData={"text": ""}, bodySize=0)
    capture.read(_write(tmp_path, ["a"], [entry]))
    assert capture.missing == 1
