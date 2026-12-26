import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording


def _parts(folder: Path, first: str = "", second: str = "", name: str = "wide") -> list[str]:
    a, b = folder / "first", folder / "second"
    SuiteRecording(
        ["two", "one"],
        {"two": "passed", "one": "passed"},
        [Call("two", "GET", "/b", 200, service=first), Call("one", "GET", "/a", 200, service=first)],
        2,
    ).save(a)
    SuiteRecording(
        [name, "idle", "red"],
        {name: "passed", "idle": "passed", "red": "failed"},
        [Call(name, "GET", path, 200, service=second) for path in ("/a", "/b")],
        3,
    ).save(b)
    for i, path in enumerate([a, b], 1):
        header, body = path.read_text().split("\n", 1)
        path.write_text(json.dumps({**json.loads(header), "unanswered": i}) + "\n" + body)
    return ["reduce", "--recording", str(a), "--recording", str(b), "--out", str(folder / "pick")]


def test_reduce_together_keeps_original_runner_order_and_empty_parts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _parts(tmp_path)
    cli.main([*args, "--same-api", "--report", "--budgets", "cover", "100"])
    out = tmp_path / "pick"
    report = json.loads((out / "reduction.json").read_text())
    assert (report["tests"], report["pool"], report["unowned"], report["unanswered"]) == (5, 3, 5, 3)
    assert "3 unanswered" in capsys.readouterr().out
    assert (out / "part-1/order.txt").read_text() == "two\none\n"
    assert (out / "part-2/order.txt").read_text() == "wide\nidle\nred\n"
    assert (out / "part-1/cover.txt").read_bytes() == b""
    assert (out / "part-2/cover.txt").read_text() == "wide\n"
    assert (out / "part-1/100.txt").read_text() == "two\none\n"
    for pick in ["cover", "100", "order"]:
        assert (out / f"{pick}.txt").read_bytes() == b"".join(
            (out / f"part-{i}/{pick}.txt").read_bytes() for i in [1, 2]
        )
    with pytest.raises(SystemExit):
        cli.main([*args, "--same-api"])
    assert "empty" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        cli.main(["reduce", "--recording", str(tmp_path / "first"), "--out", str(out)])
    assert (out / "100.txt").exists()


@pytest.mark.parametrize(("a", "b", "kept"), [("pets", "catalog", "two\none\nwide\n"), ("pets", "pets", "wide\n")])
def test_named_services_determine_which_calls_can_cover_each_other(tmp_path: Path, a: str, b: str, kept: str) -> None:
    cli.main(_parts(tmp_path, a, b))
    assert (tmp_path / "pick/cover.txt").read_text() == kept


@pytest.mark.parametrize(
    ("first", "second", "name", "flags", "error"),
    [
        ("", "", "wide", [], "--same-api"),
        ("pets", "", "wide", ["--same-api"], "service"),
        ("", "pets", "wide", ["--same-api"], "service"),
        ("", "", "one", ["--same-api"], "duplicate"),
        ("", "", "wide", ["--same-api", "--looks", "unused"], "--looks"),
    ],
)
def test_refuse_ambiguous_parts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], first: str, second: str, name: str, flags: list[str], error: str
) -> None:
    with pytest.raises(SystemExit):
        cli.main([*_parts(tmp_path, first, second, name), *flags])
    assert error in capsys.readouterr().err
    assert not (tmp_path / "pick").exists()


def test_a_call_cannot_borrow_its_owner_from_another_recording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _parts(tmp_path)
    path = tmp_path / "second"
    header, body = path.read_text().split("\n", 1)
    path.write_text(header + "\n" + body.replace('"wide"', '"two"'))
    with pytest.raises(SystemExit):
        cli.main([*args, "--same-api"])
    assert "head does not list" in capsys.readouterr().err


def test_explicit_different_hosts_need_services_even_with_same_api(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _parts(tmp_path)
    for name in ("first", "second"):
        path = tmp_path / name
        SuiteRecording([name], {name: "passed"}, [Call(name, "GET", f"https://{name}.example/pets", 200)]).save(path)
    with pytest.raises(SystemExit):
        cli.main([*args, "--same-api"])
    assert "service" in capsys.readouterr().err


def test_old_parts_and_required_tests(tmp_path: Path) -> None:
    args = _parts(tmp_path)
    for name in ("first", "second"):
        SuiteRecording([name], {name: "passed"}, [Call(name, "GET", "/pets", 200)]).save(tmp_path / name)
    keep = tmp_path / "keep.txt"
    keep.write_text("second\n")
    cli.main([*args, "--same-api", "--keep", str(keep)])
    assert (tmp_path / "pick/part-2/cover.txt").read_text() == "second\n"
    assert (tmp_path / "pick/part-1/cover.txt").read_text() == ""
    assert json.loads((tmp_path / "pick/reduction.json").read_text())["unanswered"] == 0


@pytest.mark.parametrize("invalid", [-1, True, 2.5])
def test_bad_unanswered_count(tmp_path: Path, invalid: object) -> None:
    source = tmp_path / "suite"
    source.write_text(json.dumps({"tests": [], "outcomes": {}, "unanswered": invalid}))
    with pytest.raises(ValueError, match="unanswered"):
        SuiteRecording.load(source)


def test_refuse_an_interrupted_part_even_with_matching_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _parts(tmp_path)
    path = tmp_path / "second"
    head, body = path.read_text().split("\n", 1)
    path.write_text(json.dumps({**json.loads(head), "complete": False}) + "\n" + body)
    with pytest.raises(SystemExit):
        cli.main([*args, "--same-api"])
    assert "incomplete" in capsys.readouterr().err
    assert not (tmp_path / "pick").exists()
