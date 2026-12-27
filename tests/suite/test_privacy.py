import gzip
import json
import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.cli import main
from lesstests.privacy import private_file
from lesstests.record.proxy import ExchangeLog
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.repair.suite_repair import RepairReport
from lesstests.select.selection import Budget, CoverBudget
from lesstests.subject.java import JavaTest, Outcome
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker
from lesstests.suite.plugin.lesstests_marks import LogStatus
from lesstests.suite.watch import ArrivalLog, SuiteJoin


def _arrival(folder: Path) -> ArrivalLog:
    path = folder / "exchanges.jsonl"
    status = LogStatus(path)
    status.start()
    return ArrivalLog(private_file(path), threading.Lock(), {}, status)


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
    arrival = _arrival(tmp_path)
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
    log = _arrival(tmp_path)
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


@pytest.mark.parametrize("value", ["test", "admin", "secret", "password", "1234", 123456789, 1, False])
def test_plain_values_only_hide_whole_values_or_path_segments(value: object) -> None:
    from lesstests.suite.display import Display

    body = json.dumps({"password": value}).encode()
    display = Display(SuiteRecording([], {}, [Call("one", "POST", "/x", 200, body)]))
    word = value if isinstance(value, str) else json.dumps(value)
    test = f"tests/{word}/test_{word}_login.py::test_user[{word}]"
    assert display.cell(test, "Only test") == test
    assert display.cell("1", "Requests") == "1"
    assert display.cell(f"GET /{word}/x", "Operation") == "(hidden)"
    assert display.cell(f"modeType {json.dumps(value)}", "Detail") == "(hidden)"
    assert display.cell(word, "Command") == "(hidden)"
    assert display.cell(f"not{word}", "Command") == f"not{word}"


def test_errors_keep_file_reason_and_other_lines() -> None:
    from lesstests.privacy import message

    original = "reduce: suite.jsonl has unknown test login[token=abc]\nsecond failure\nCookie: sid=abc"
    assert message(original) == "reduce: suite.jsonl has unknown test login[(hidden)\nsecond failure\n(hidden)"
    assert message('problem with "password": "first\nsecond"') == 'problem with "(hidden)'
    assert message("proxy: /path?access_token%3Dabc") == "proxy: /path?(hidden)"


@pytest.mark.skipif(os.name != "posix", reason="Unix permissions")
@pytest.mark.parametrize("denied", [True, False])
def test_links_and_writable_files_owned_by_another_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, denied: bool
) -> None:
    from lesstests.suite.plugin.lesstests_marks import MarkWriter

    def refuse(fd: int, mode: int) -> None:
        raise PermissionError

    if denied:
        monkeypatch.setattr(os, "fchmod", refuse)
    for name in ("marks", "suite"):
        target = tmp_path / name
        target.write_text("before")
        path = tmp_path / f"{name}.link" if not denied else target
        if not denied:
            path.symlink_to(target)
        if name == "suite":
            SuiteRecording([], {}, []).save(path)
            assert SuiteRecording.load(target).tests == []
        else:
            writer = MarkWriter(str(path))
            writer.pytest_runtest_logstart("one")
            writer.pytest_runtest_logreport(
                SimpleNamespace(nodeid="one", outcome="passed", failed=False, skipped=False, when="call", passed=True)
            )
            writer.pytest_runtest_logfinish("one")
            writer.pytest_unconfigure()
            assert json.loads(target.read_text())["test"] == "one"


def test_streamed_reports_hide_credentials_repeated_in_later_calls(tmp_path: Path) -> None:
    source, out = tmp_path / "suite.jsonl", tmp_path / "pick"
    calls = [
        Call("first", "GET", "/login", 200, answer_body=b'{"password":"example_repeat"}'),
        Call("next", "GET", "/x?command=example_repeat", 200),
    ]
    SuiteRecording(["first", "next"], {"first": "passed", "next": "passed"}, calls).save(source)
    main(["reduce", "--recording", str(source), "--out", str(out), "--report"])
    for name in ("report.md", "report.html"):
        text = (out / name).read_text()
        assert "example_repeat" not in text and "(hidden)" in text


@pytest.mark.skipif(os.name != "posix", reason="Unix permissions")
def test_export_and_daily_plan_are_private_and_exclusive(tmp_path: Path) -> None:
    from lesstests.suite.daily import DailyPick
    from lesstests.suite.postman import PostmanCollection

    collection = tmp_path / "collection.json"
    collection.write_text(json.dumps({"info": {}, "item": [{"name": "a", "request": {"method": "GET"}}]}))
    (tmp_path / "marks.jsonl").write_text(
        json.dumps({"test": "a", "outcome": "passed", "source": "a" * 64, "start_ns": 10, "end_ns": 20})
    )
    (tmp_path / "exchanges.jsonl").write_text(json.dumps({"ns": 11, **Call("a", "GET", "/", 200).to_dict()}))
    main(["join", "--run", str(tmp_path)])
    main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path / "pick")])
    daily = DailyPick(tmp_path, ["a"])
    export = PostmanCollection(collection, None)
    for name, save in (("daily.json", daily.save), ("smaller.json", export.export)):
        target = tmp_path / name
        save(target)
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        with pytest.raises(FileExistsError):
            save(target)


def test_display_skips_decoding_an_unrelated_upload_but_reads_later_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from urllib import parse

    from lesstests.suite.display import Display

    unquote = parse.unquote_plus
    decoded = []

    def observe(value: str, *args, **kwargs) -> str:
        decoded.append(len(value))
        return unquote(value, *args, **kwargs)

    monkeypatch.setattr(parse, "unquote_plus", observe)
    data = b"upload=" + b"%fe+" * 65536 + b"&%61uth%5FtoKen=example%2Bvalue%3D%26&password=example+space"
    display = Display(SuiteRecording([], {}, [Call("login", "POST", "/x", 200, gzip.compress(data))]))
    assert 0 < max(decoded) < 100
    assert display.cell("example+value=&", "Command") == "(hidden)"
    assert display.cell("example space", "Command") == "(hidden)"


def test_display_reads_form_fields_in_malformed_binary_and_unicode_bodies() -> None:
    from lesstests.suite.display import Display

    call = Call(
        "login",
        "POST",
        "/x",
        200,
        b"\xe2&api-%E2%84%AAey=example%FFafter&password=example=more&&",
        b"\xffpass=skip&cooKie=id%3Dexample_cookie%3B+HttpOnly&token=example\xfe",
    )
    display = Display(SuiteRecording([], {}, [call]))
    for value in ("example�after", "example=more", "example_cookie", "example�"):
        assert display.cell(value, "Command") == "(hidden)"


def test_display_decodes_labelled_form_before_matching_names(monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.api_traffic.request_body_decompression import Brotli
    from lesstests.suite.display import Display

    monkeypatch.setattr(
        Brotli, "read", staticmethod(lambda data: b"%74oken=example%2Bvalue" if data == b"br" else None)
    )
    call = Call("login", "POST", "/x", 200, b"br", codings=("br", ""))
    assert Display(SuiteRecording([], {}, [call])).cell("example+value", "Command") == "(hidden)"


NESTED = [
    "user[password]",
    "user[0][token]",
    "data[attributes][api_key]",
    "password[]",
    "token[value]",
    "[secret]",
    "user.password",
    "Users[0].AccessToken",
    "user name[password]",
    "gebruiker\u00e9[password]",
]


def test_a_broken_byte_in_an_outer_name_does_not_show_the_credential() -> None:
    from lesstests.suite.display import Display

    call = Call("login", "POST", "/x", 200, b"id=1&us\xffer[password]=p@ss:w/rd-long", b"\xffpassword=skip")
    assert Display(SuiteRecording([], {}, [call])).values == {"p@ss:w/rd-long"}


@pytest.mark.parametrize("name", NESTED)
@pytest.mark.parametrize("place", ["raw", "encoded", "answer", "query", "encoded query", "multipart", "json"])
def test_a_credential_below_another_name_is_hidden(name: str, place: str) -> None:
    """Rails, PHP and qs write a nested field as one name, which must hide the same value as nested JSON."""
    from urllib.parse import quote, quote_plus

    from lesstests.suite.display import Display

    secret = "p@ss:w/rd-long"
    target, body, answer = "/x", b"", b""
    match place:
        case "raw":
            body = f"id=1&{name}={secret}&kind=2".encode()
        case "encoded":
            body = f"id=1&{quote_plus(name)}={quote_plus(secret)}&kind=2".encode()
        case "answer":
            answer = f"id=1&{name}={secret}".encode()
        case "query":
            target = f"/x?id=1&{name}={secret}"
        case "encoded query":
            target = f"/x?id=1&{quote(name, safe='')}={quote(secret, safe='')}"
        case "multipart":
            head = f'--b\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
            body = f"{head}{secret}\r\n--b--\r\n".encode()
        case _:
            body = json.dumps({name: secret}).encode()
    display = Display(SuiteRecording([], {}, [Call("login", "POST", target, 200, body, answer)]))
    assert display.cell(secret, "Command") == "(hidden)"
    assert display.cell(f"test_login[{secret}]", "Only test") == "(hidden)"
    assert display.cell(f"GET /x/{quote(secret, safe='')}", "Operation") == "(hidden)"


@pytest.mark.parametrize(
    "body",
    [
        b"user[password_hint]=a pet name",
        b"tokens[0]=a pet name",
        b"user.passwords=a pet name",
        b"mytoken.kind=a pet name",
        b"var page; window.token = 1; title=a pet name",
        b'<input name="user.password" value=a pet name>',
        b"{window.token=1;title=a pet name",
    ],
)
def test_other_names_and_code_do_not_hide_words(body: bytes) -> None:
    from lesstests.suite.display import Display

    display = Display(SuiteRecording([], {}, [Call("page", "GET", "/x", 200, b"", body)]))
    assert not display.values


@pytest.mark.parametrize(
    "text", ["password[]=abc", "user[password][]=abc", "token[value]=abc", "user%5Btoken%5D%5B0%5D%3Dabc"]
)
def test_messages_hide_a_credential_with_an_index(text: str) -> None:
    from lesstests.privacy import message

    assert "abc" not in message(f"GET /x?{text}")
    assert message("test_token[admin]: no answer") == "test_token[admin]: no answer"
