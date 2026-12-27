import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording


def test_incomplete_uploads_keep_the_passing_owners_for_every_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tests = ["first", "second", "copy", "also", "bad"]
    calls = [
        Call.from_dict({"test": test, "method": "POST", "target": "/upload", "status": 401, "incomplete_upload": True})
        for test in ("first", "first", "second", "bad")
    ]
    calls += [Call(test, "POST", "/upload", 401) for test in ("copy", "also")]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, {**dict.fromkeys(tests, "passed"), "bad": "failed"}, calls).save(path)
    out = tmp_path / "pick"
    args = ["reduce", "--recording", str(path), "--out", str(out), "--report", "--budgets"]
    cli.main([*args, "cover", "50"])
    for name in ("cover", "50"):
        assert (out / f"{name}.txt").read_text().splitlines() == ["first", "second"]
    message = "3 calls have an incomplete upload"
    assert message in capsys.readouterr().out
    assert message in (out / "report.md").read_text()
    cli.main(["why", "first", "--recording", str(path), "--pick", str(out)])
    assert "incomplete upload" in capsys.readouterr().out
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["incomplete_uploads"] == 3 and "required_tests" not in summary
    with pytest.raises(SystemExit):
        cli.main([*args, "25"])
    assert "incomplete upload" in capsys.readouterr().err
    keep = tmp_path / "keep"
    keep.write_text("first\ncopy\n")
    cli.main([*args, "75", "--keep", str(keep)])
    assert (out / "75.txt").read_text().splitlines() == ["first", "second", "copy"]
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["required_tests"] == 2 and summary["picks"]["75%"]["only_keep"] == 1


def test_cache_preserves_incomplete_uploads_with_a_large_answer(tmp_path: Path) -> None:
    from lesstests.suite.layout import SuiteFile

    path = tmp_path / "suite.jsonl"
    call = Call("one", "POST", "/", 413, answer_body=b"x" * 8192, incomplete_upload=True)
    SuiteRecording(["one"], {"one": "passed"}, [call]).save(path)
    with path.open() as stream:
        source = SuiteFile(stream, remember=True)
        assert list(source) == list(source) == [call]
    with pytest.raises(ValueError, match="incomplete upload"):
        Call("one", "POST", "/", 413, request_body=b"partial", incomplete_upload=True)


def test_incomplete_upload_and_keep_reserve_seats_beside_a_form_field(tmp_path: Path) -> None:
    import gzip

    tests = ["form", "cut", "listed", "copy"]
    calls = [
        Call("form", "POST", "/", 401, gzip.compress(b"flavor=lime"), codings=("gzip", "")),
        Call("cut", "POST", "/", 401, incomplete_upload=True),
        Call("listed", "POST", "/", 401),
        Call("copy", "POST", "/", 401),
    ]
    path, keep, out = tmp_path / "suite.jsonl", tmp_path / "keep", tmp_path / "pick"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(path)
    keep.write_text("listed\n")
    cli.main(["reduce", "--recording", str(path), "--keep", str(keep), "--out", str(out), "--budgets", "cover", "75"])
    for label in ("cover", "75"):
        assert (out / f"{label}.txt").read_text().splitlines() == ["form", "cut", "listed"]
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["items"]["fields"] == summary["incomplete_uploads"] == summary["required_tests"] == 1


def test_combine_keeps_the_only_incomplete_upload_across_parts(tmp_path: Path) -> None:
    first, second, out = tmp_path / "first", tmp_path / "second", tmp_path / "pick"
    SuiteRecording(["copy"], {"copy": "passed"}, [Call("copy", "POST", "/", 401)]).save(first)
    call = Call("cut", "POST", "/", 401, incomplete_upload=True)
    SuiteRecording(["cut"], {"cut": "passed"}, [call]).save(second)
    cli.main(["reduce", "--recording", str(first), "--recording", str(second), "--same-api", "--out", str(out)])
    assert (out / "part-1/cover.txt").read_bytes() == b""
    assert (out / "part-2/cover.txt").read_text() == "cut\n"
    assert json.loads((out / "reduction.json").read_text())["incomplete_uploads"] == 1
