import hashlib
import json
from pathlib import Path

import pytest

from lesstests.cli import main
from lesstests.suite.layout import Call, SuiteRecording


@pytest.fixture
def pick(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    kept = ["case", "caseB", "caseC", "caseD", "caseE"]
    tests = [*kept, "dropped", "empty", "failed"]
    calls = [Call(test, "GET", "/pets", 200) for test in kept]
    calls += [
        Call("caseE", "GET", "/pets?filter=1", 200, answer_body=b'{"price":2}'),
        Call("dropped", "GET", "/pets", 200),
        Call("dropped", "GET", "/pets?filter=2", 200, answer_body=b'{"price":3}'),
        Call("failed", "GET", "/error", 500),
    ]
    source, out, keep = tmp_path / "suite.jsonl", tmp_path / "pick", tmp_path / "keep"
    SuiteRecording(tests, {**dict.fromkeys(tests, "passed"), "failed": "failed"}, calls).save(source)
    keep.write_text("\n".join(kept))
    args = ["--recording", str(source)]
    main(["reduce", *args, "--out", str(out), "--keep", str(keep)])
    keep.write_text("case\n")
    main(["reduce", *args, "--out", str(out / "small"), "--budgets", "17", "--keep", str(keep)])
    capsys.readouterr()
    return [*args, "--pick", str(out)]


def test_reports_calls_and_each_items_actual_owners(pick: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    main(["why", "ropp", *pick])
    text = capsys.readouterr().out
    assert "Dropped" in text and "dropped" in text
    assert "1. GET /pets 200" in text and "2. GET /pets 200" in text
    assert "case, caseB, caseC (+2 more)" in text and "caseD" not in text
    assert "Response field GET /pets .price" in text and "Query parameter GET /pets filter" in text
    assert text.count("caseE") == 2 and "Lost" not in text


def test_loss_and_unique_are_relative_to_the_list(pick: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    main(["why", "caseE", *pick])
    text = capsys.readouterr().out
    assert "Kept" in text and "Only here" in text and "filter" in text and "price" in text
    main(["why", "dropped", *pick[:-1], str(Path(pick[-1]) / "small/17.txt")])
    text = capsys.readouterr().out
    assert text.count("Lost") == 2 and "filter" in text and "price" in text and "case" in text
    main(["why", "dropped", *pick[:-1], str(Path(pick[-1]) / "small")])
    assert capsys.readouterr().out == text


def test_match_and_exclusions(pick: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    main(["why", "case", *pick])
    assert "Kept" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["why", "cas", *pick])
    error = capsys.readouterr().err
    assert "caseB" in error and "caseE" in error
    with pytest.raises(SystemExit):
        main(["why", "absent", *pick])
    assert "No test" in capsys.readouterr().err
    for test, reason in [("failed", "failed"), ("empty", "no requests")]:
        main(["why", test, *pick])
        text = capsys.readouterr().out
        assert "Outside" in text and reason in text


def test_invalid_saved_list(pick: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    (Path(pick[-1]) / "cover.txt").write_text("absent\n")
    with pytest.raises(SystemExit):
        main(["why", "case", *pick])
    assert "pick" in capsys.readouterr().err


def test_masks_matches_owners_and_calls(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tests = ["alpha-hiddenvalue", "alpha-visible", "other"]
    calls = [Call(t, "GET", "/hiddenvalue?token=hiddenvalue", 200) for t in tests]
    source = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
    keep = tmp_path / "must"
    keep.write_text(tests[0])
    args = ["--recording", str(source)]
    main(["reduce", *args, "--out", str(tmp_path), "--keep", str(keep)])
    args += ["--pick", str(tmp_path)]
    capsys.readouterr()
    with pytest.raises(SystemExit):
        main(["why", "alpha", *args])
    error = capsys.readouterr().err
    assert "hiddenvalue" not in error and "(hidden)" in error
    for test in ("other", tests[0]):
        main(["why", test, *args])
        text = capsys.readouterr().out
        assert "hiddenvalue" not in text and "(hidden)" in text


def test_why_refuses_different_calls_with_matching_counts(pick: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    source = Path(pick[1])
    source.write_bytes(source.read_bytes().replace(b"/pets", b"/cats"))
    with pytest.raises(SystemExit):
        main(["why", "case", *pick])
    result = capsys.readouterr()
    assert "recording" in result.err and "/cats" not in result.out


def test_why_warns_when_an_old_pick_has_no_hash(pick: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    path = Path(pick[-1]) / "reduction.json"
    summary = json.loads(path.read_text())
    summary.pop("recording_sha256", None)
    path.write_text(json.dumps(summary))
    main(["why", "case", *pick])
    result = capsys.readouterr()
    assert "Kept" in result.out
    assert "could not check" in result.err and "recording" in result.err


def test_pick_hash_covers_the_exact_recording_bytes(tmp_path: Path) -> None:
    source = tmp_path / "input"
    SuiteRecording(["a"], {"a": "passed"}, [Call("a", "GET", "/pets", 200)]).save(source)
    raw = b"\r\n" + source.read_bytes().replace(b"\n", b"\r\n") + b"\r\n"
    source.write_bytes(raw)
    main(["reduce", "--recording", str(source), "--out", str(tmp_path)])
    summary = json.loads((tmp_path / "reduction.json").read_text())
    assert summary["recording_sha256"] == hashlib.sha256(raw).hexdigest()
    main(["why", "a", "--recording", str(source), "--pick", str(tmp_path)])


def test_why_summarizes_the_decision_before_the_first_request(
    pick: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    main(["why", "dropped", *pick])
    top = capsys.readouterr().out.split("1. GET")[0]
    assert "2 requests" in top and "Kept tests cover every recorded item" in top
    main(["why", "caseE", *pick])
    top = capsys.readouterr().out.split("1. GET")[0]
    assert "Items unique to this test in the pick: 2" in top


@pytest.mark.parametrize("tail", [b"", b"\r\n--part--\r\n", b"\r\n--part--\r\nepilogue", b"\r\n--part\r\ncut"])
def test_multipart_credentials_are_hidden_even_in_partial_forms(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tail: bytes
) -> None:
    body = (
        b'--part\r\nContent-Disposition: form-data; name="note"\r\n\r\nvisible\r\n'
        b'--part\r\nContent-Disposition: form-data;\r\n name="access-token"\r\nContent-Type: text/plain\r\n\r\n'
        b"hiddenvalue" + tail
    )
    tests = ["case-hiddenvalue", "case-visible"]
    calls = [Call(test, "POST", "/hiddenvalue?command=hiddenvalue", 200, body) for test in tests]
    source = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
    args = ["--recording", str(source)]
    main(["reduce", *args, "--out", str(tmp_path), "--report"])
    for name in ("report.md", "report.html"):
        assert "hiddenvalue" not in (tmp_path / name).read_text()
    args += ["--pick", str(tmp_path)]
    main(["why", tests[0], *args])
    assert "hiddenvalue" not in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["why", "case-", *args])
    error = capsys.readouterr().err
    assert "hiddenvalue" not in error and "case-visible" in error


@pytest.mark.parametrize(
    "header",
    [
        b"form-data; name*=%61ccess%2Dtoken",
        b"form-data; name*=UTF-8''access%2Dtoken",
        b"form-data; name*=iso-8859-1'en'access%2Dtoken",
        b'form-data; name*0="access-"; name*1="token"',
        b"form-data; name*1*=%2Dtoken; name*0*=utf-8'en'access",
        b'form-data; name="access\\-token"',
        b"FORM-DATA; NAME*=Utf-8''ACCESS%2dTOKEN",
        b"form-data; name*=utf-8''access%2Dtoken; filename*=utf-8''a%20b.txt",
        b"form-data;\r\n name*=utf-8''access%2Dtoken",
        # A server may read one of these names, although they do not follow the standard.
        b'form-data; name="note"; name="access-token"',
        b"form-data; name=\"note\"; name*=utf-8''access%2Dtoken",
        b'form-data; name*0="access-"; name*2="token"',
        b'form-data; name="access\\-token',
        b"form-data; name*=utf-8'access%2Dtoken",
        b'form-data name="access-token"',
        b'name="access-token"',
    ],
)
def test_every_spelling_of_a_multipart_credential_name_is_hidden(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], header: bytes
) -> None:
    parts = [
        b'form-data; name="note"\r\n\r\nvisiblevalue',
        header + b"\r\n\r\nfirstvalue",
        header + b"\r\n\r\nlastvalue",
    ]
    body = b"".join(b"--part\r\nContent-Disposition: " + part + b"\r\n" for part in parts) + b"--part--\r\n"
    tests = ["case-firstvalue", "case-lastvalue", "case-visiblevalue"]
    source = tmp_path / "suite.jsonl"
    calls = [Call(test, "POST", f"/{test}", 200, body) for test in tests]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
    args = ["--recording", str(source)]
    main(["reduce", *args, "--out", str(tmp_path), "--report"])
    shown = [(tmp_path / name).read_text() for name in ("report.md", "report.html")]
    capsys.readouterr()
    for test in tests:
        main(["why", test, *args, "--pick", str(tmp_path)])
    shown.append(capsys.readouterr().out)
    for text in shown:
        assert "firstvalue" not in text and "lastvalue" not in text and "case-visiblevalue" in text


def test_a_part_with_bare_line_feeds_is_hidden(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    body = b'--part\nContent-Disposition : form-data; name="access-token"\n\nhiddenvalue\n--part--\n'
    source = tmp_path / "suite.jsonl"
    SuiteRecording(
        ["a-hiddenvalue"], {"a-hiddenvalue": "passed"}, [Call("a-hiddenvalue", "POST", "/", 200, body)]
    ).save(source)
    main(["reduce", "--recording", str(source), "--out", str(tmp_path), "--report"])
    assert "hiddenvalue" not in (tmp_path / "report.md").read_text()
