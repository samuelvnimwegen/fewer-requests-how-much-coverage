import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from lesstests.cli import main
from lesstests.suite.layout import Call, SuiteRecording


def _fixture(tmp_path: Path) -> tuple[Path, Path, dict[str, Any]]:
    tests = ["plain", "checked", "wide"]
    calls = [
        Call("plain", "GET", "/row", 200, answer_body=b'{"ok":true}'),
        Call("checked", "GET", "/row", 200, answer_body=b'{"ok":true}'),
        Call("wide", "GET", "/row?extra=1", 200, answer_body=b'{"ok":true,"other":3}'),
        Call("wide", "GET", "/second", 200),
    ]
    source, looks = tmp_path / "suite.jsonl", tmp_path / "looks.json"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
    change = {"answer": 1, "operation": "GET /row", "status": 200, "path": ["ok"], "command": None, "run": 5}
    rows: dict[str, Any] = {
        "plain": {"reason": "run limit", "checks": []},
        "checked": {"reason": "", "checks": [{**change, "change": "wrong value.boolean"}]},
        "wide": {"reason": "", "checks": [{**change, "change": "missing field"}]},
    }
    data = {"recording_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "tests": rows}
    looks.write_text(json.dumps(data))
    return source, looks, data


def test_keep_distinct_changes_to_the_same_field_and_report_them(tmp_path: Path) -> None:
    source, looks, _ = _fixture(tmp_path)
    args = ["reduce", "--recording", str(source), "--out"]
    main([*args, str(tmp_path / "ordinary")])
    assert (tmp_path / "ordinary/cover.txt").read_text() == "wide\n"
    out = tmp_path / "observed"
    main([*args, str(out), "--looks", str(looks), "--report", "--budgets", "cover", "67"])
    assert (out / "cover.txt").read_text() == (out / "67.txt").read_text() == "checked\nwide\n"
    value = json.loads((out / "reduction.json").read_text())
    assert value["observed_checks"] == value["items"]["check"] == value["picks"]["cover"]["items"]["check"] == 2
    for report in ("report.md", "report.html"):
        content = (out / report).read_text()
        assert "Observed check" in content and "missing field" in content and "wrong value.boolean" in content
    assert json.loads((out / "limits.json").read_text())["67%"]["families"]["check"]["lost"] == 0


def test_percentage_requires_checks_even_if_more_traffic_would_fit_without_them(tmp_path: Path) -> None:
    source, looks, data = _fixture(tmp_path)
    out = tmp_path / "picks"
    args = ["reduce", "--recording", str(source), "--out", str(out), "--looks", str(looks), "--budgets", "33"]
    with pytest.raises(SystemExit):
        main(args)
    assert not (out / "33.txt").exists()
    data["tests"]["wide"]["checks"] = []
    looks.write_text(json.dumps(data))
    main([*args, "--report"])
    assert (out / "33.txt").read_text() == "checked\n"
    assert json.loads((out / "limits.json").read_text())["33%"]["families"]["check"]["lost"] == 0


@pytest.mark.parametrize(
    "bad", ["recording", "test", "reason", "answer", "operation", "status", "change", "path", "command"]
)
def test_refuse_a_different_recording_or_impossible_check(tmp_path: Path, bad: str) -> None:
    source, looks, data = _fixture(tmp_path)
    row = data["tests"]["checked"]
    if bad == "recording":
        source.write_bytes(source.read_bytes().replace(b"extra=1", b"extra=2"))
    elif bad == "test":
        del data["tests"]["plain"]
    elif bad == "reason":
        row["reason"] = "run limit"
    else:
        row["checks"][0][bad] = {"answer": 3, "path": ["other"], "status": 404}.get(bad, "wrong")
    looks.write_text(json.dumps(data))
    with pytest.raises(SystemExit) as stopped:
        main(["reduce", "--recording", str(source), "--out", str(tmp_path / "out"), "--looks", str(looks)])
    assert stopped.value.code == 2
    assert not (tmp_path / "out").exists()


def test_equivalent_checks_are_shared_and_run_numbers_are_ignored(tmp_path: Path) -> None:
    source, looks, data = _fixture(tmp_path)
    check = data["tests"]["checked"]["checks"][0]
    data["tests"]["wide"]["checks"] = [{**check, "run": 10}]
    looks.write_text(json.dumps(data))
    main(["reduce", "--recording", str(source), "--out", str(tmp_path / "out"), "--looks", str(looks)])
    assert (tmp_path / "out/cover.txt").read_text() == "wide\n"
    assert json.loads((tmp_path / "out/reduction.json").read_text())["items"]["check"] == 1


def test_openapi_and_observed_checks_are_both_in_the_report(tmp_path: Path) -> None:
    source, looks, _ = _fixture(tmp_path)
    api = tmp_path / "api.json"
    api.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/row": {"get": {}}}}))
    out = tmp_path / "picks"
    main(
        [
            "reduce",
            "--recording",
            str(source),
            "--out",
            str(out),
            "--openapi",
            str(api),
            "--looks",
            str(looks),
            "--report",
        ]
    )
    assert (out / "cover.txt").read_text() == "checked\nwide\n"
    for name in ("report.md", "report.html"):
        content = (out / name).read_text()
        assert "3 calls from OpenAPI (1 to 3)" in content
        assert "1 call from the guess (4)" in content
        assert "2 observed checks" in content


def test_listed_test_covers_its_check_and_leaves_one_place_for_the_other(tmp_path: Path) -> None:
    source, looks, data = _fixture(tmp_path)
    rows = data["tests"]
    rows["plain"] = rows["wide"]
    rows["wide"] = {"reason": "", "checks": []}
    looks.write_text(json.dumps(data))
    keep = tmp_path / "keep.txt"
    keep.write_text("plain\n")
    out = tmp_path / "picks"
    args = [
        "reduce",
        "--recording",
        str(source),
        "--out",
        str(out),
        "--keep",
        str(keep),
        "--looks",
        str(looks),
        "--report",
        "--budgets",
    ]
    main([*args, "67"])
    assert (out / "67.txt").read_text() == "plain\nchecked\n"
    with pytest.raises(SystemExit):
        main([*args, "33"])
    rows["checked"]["checks"] = []
    looks.write_text(json.dumps(data))
    main([*args, "33"])
    assert (out / "33.txt").read_text() == "plain\n"


def test_why_uses_the_same_checks_and_routes_as_reduce(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source, looks, _ = _fixture(tmp_path)
    api = tmp_path / "api.json"
    api.write_text(json.dumps({"openapi": "3.0.0", "paths": {"/row": {"get": {}}}}))
    out = tmp_path / "pick"
    options = ["--recording", str(source), "--looks", str(looks), "--openapi", str(api)]
    main(["reduce", "--out", str(out), *options])
    why = ["why", "checked", "--pick", str(out)]
    capsys.readouterr()
    for partial in [options[:2], options[:4]]:
        with pytest.raises(SystemExit) as stopped:
            main([*why, *partial])
        assert stopped.value.code == 2
    main([*why, *options])
    text = capsys.readouterr().out
    assert "Observed check GET /row 200 wrong value.boolean" in text
    assert "Only here" in text and "wide" in text and "missing field" not in text
