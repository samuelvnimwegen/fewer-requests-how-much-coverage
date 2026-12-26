import gzip
import json
import os
import stat
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.proxy import ExchangeLog
from lesstests.record.recording import RecordedTest, Recording
from lesstests.repair.study import RepairReport
from lesstests.select.selection import Budget, CoverBudget
from lesstests.subject.java import JavaTest, Outcome
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker
from lesstests.suite.watch import ArrivalLog, SuiteJoin


def test_reports_hide_values_in_other_fields_but_picks_keep_exact_ids(tmp_path: Path) -> None:
    name = "test_x.py::test_login[token=title_value]"
    calls = [
        Call(
            name,
            "POST",
            "/x?access_Token=query%20value&command=query+value",
            200,
            gzip.compress(b'{"a":[{"password":"input_value"}],"type":"input_value"}'),
            b'{"a":[{"clientSecret":"output_value"}]}',
        ),
        Call("regular", "POST", "/x?command=output_value", 200, b'{"type":"normal"}'),
        Call("form", "POST", "/x?command=form_value", 200, b"api-key=form_value"),
    ]
    tests = [call.test for call in calls]
    recording = SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls)
    picker = SuitePicker(recording)
    picker.reduce([CoverBudget(), Budget(0.5)], tmp_path, report=True)
    for file in ("report.md", "report.html"):
        text = (tmp_path / file).read_text()
        assert "hidden" in text and "normal" in text and "POST /x" in text
        for value in ("title_value", "query value", "input_value", "output_value", "form_value"):
            assert value not in text
    assert (tmp_path / "cover.txt").read_text().splitlines() == tests
    assert recording.calls == calls


@pytest.mark.parametrize(
    "label",
    [
        "Authorization: Bearer ",
        "Proxy-Authorization: Basic ",
        "Cookie: session=",
        "Set-Cookie: id=",
        "x-api-key=",
        "API_Key%3D",
        "passWord=",
        "refreshToken=",
        '"client_secret": "',
        "access_token=",
        "Bearer ",
    ],
)
def test_proxy_and_cli_hide_labelled_values(tmp_path: Path, label: str, capsys: pytest.CaptureFixture[str]) -> None:
    message = f"example[{label}madeup_value]"
    path = tmp_path / "bad.jsonl"
    SuiteRecording([], {}, [Call(message, "GET", "/x", 200)]).save(path)
    with pytest.raises(SystemExit):
        main(["reduce", "--recording", str(path), "--out", str(tmp_path)])
    log = ExchangeLog()
    log.fail(message)
    arrival = ArrivalLog(tmp_path / "exchanges.jsonl")
    arrival.fail(message)
    arrival.close()
    for output in (capsys.readouterr().err, log.take()[1][0], (tmp_path / "exchanges.jsonl").read_text()):
        assert "madeup_value" not in output and "hidden" in output


def test_repair_hides_names_in_prose_only() -> None:
    repair = {
        "test": "test[password=example1]",
        "added": ["test[token=example2]"],
        "candidates": [],
        "runs": 1,
        "finished": True,
        "repaired": True,
    }
    report = RepairReport(
        {"kept": 1, "red_alone": ["red"], "red_in_some_runs": [], "repairs": [repair], "green": True, "repaired": 2}
    )
    assert "example" not in report.markdown() and "hidden" in report.markdown()
    assert "example1" in str(repair["test"])


@pytest.mark.skipif(os.name != "posix", reason="Unix permissions")
def test_private_recordings_keep_original_values_and_close_existing_permissions(tmp_path: Path) -> None:
    path = tmp_path / "suite.jsonl"
    path.touch(mode=0o644)
    path.chmod(0o644)
    recording = SuiteRecording(["user"], {"user": "passed"}, [Call("user", "POST", "/x?token=sample", 200)])
    recording.save(path)
    assert SuiteRecording.load(path) == recording
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    exchange = Exchange(
        HttpRequest("POST", "/x?token=sample", Headers((("Authorization", "example"),)), Body(b"sample")),
        HttpResponse(200, "OK", Headers((("Set-Cookie", "sample"),)), Body(b"example")),
    )
    log = ArrivalLog(tmp_path / "exchanges.jsonl")
    log.add(exchange)
    log.close()
    assert "token=sample" in json.loads((tmp_path / "exchanges.jsonl").read_text())["target"]
    SuiteJoin([]).write(tmp_path)
    java = Recording(tmp_path / "legacy")
    java.save(RecordedTest(JavaTest("Counter", "read"), Outcome.PASSED, 1, [exchange]))
    assert java.records()[0].exchanges == [exchange]
    for file in tmp_path.rglob("*"):
        if file.is_file():
            assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_argument_errors_do_not_echo_credentials(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["reduce", "--recording", "file", "--out", "pick", "--token", "example_value"])
    error = capsys.readouterr().err
    assert "example_value" not in error and "hidden" in error


def test_secret_header_values_in_json_can_reappear_without_the_header_name(tmp_path: Path) -> None:
    calls = [
        Call("first", "GET", "/x?command=example_bearer", 200, b'{"Authorization":"Bearer example_bearer"}'),
        Call(
            "second",
            "GET",
            "/x?command=example_cookie",
            200,
            answer_body=b'{"Set-Cookie":"id=example_cookie; HttpOnly"}',
        ),
    ]
    tests = [call.test for call in calls]
    SuitePicker(SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls)).reduce(
        [CoverBudget()], tmp_path, report=True
    )
    text = (tmp_path / "report.md").read_text()
    assert "hidden" in text and "example_" not in text
