import json
import random
from itertools import combinations
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.select.selection import Budget, CoverBudget
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker


def _suite() -> SuiteRecording:
    calls = [
        Call("one", "GET", "/a", 200),
        Call("two", "GET", "/b", 200),
        Call("wide", "GET", "/a", 200),
        Call("wide", "GET", "/b", 200),
        Call("third", "GET", "/c", 200),
        Call("red", "GET", "/failed", 500),
    ]
    outcomes = dict.fromkeys(["wide", "third", "two", "one", "quiet"], "passed")
    outcomes.update(red="failed", skip="skipped")
    return SuiteRecording(list(outcomes), outcomes, calls)


def _command(folder: Path, keep: str) -> list[str]:
    _suite().save(folder / "suite.jsonl")
    (folder / "must.txt").write_text(keep)
    return [
        "reduce",
        "--recording",
        str(folder / "suite.jsonl"),
        "--keep",
        str(folder / "must.txt"),
        "--out",
        str(folder / "picks"),
    ]


def test_keep_reserves_places_and_covers_only_the_gap(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main([*_command(tmp_path, "one\n\none\n"), "--report", "--budgets", "cover", "25", "100"])
    out = tmp_path / "picks"
    assert (out / "cover.txt").read_text() == "third\ntwo\none\n"
    assert (out / "25.txt").read_text() == "one\n"
    assert (out / "100.txt").read_text() == "wide\nthird\ntwo\none\n"
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["required_tests"] == 1
    assert summary["picks"]["cover"]["only_keep"] == 1
    assert summary["picks"]["100%"]["only_keep"] == 0
    assert "only because of --keep" in capsys.readouterr().out
    for name in ("report.md", "report.html"):
        text = (out / name).read_text()
        assert "only because of --keep" in text
    limits = json.loads((out / "limits.json").read_text())["25%"]
    assert limits["tests_for_all"] == 3
    assert limits["families"]["operation"] == {"total": 3, "minimum_loss": 2, "lost": 2, "tests_for_all": 3}


def test_keep_budget_error_still_writes_the_cover(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = _command(tmp_path, "one\ntwo\n")
    out = tmp_path / "picks"
    out.mkdir()
    (out / "cover.txt").write_text("previous\n")
    with pytest.raises(SystemExit) as error:
        cli.main([*args, "--budgets", "cover", "25"])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "25%" in message and "1 test" in message and "--keep" in message and "2 tests" in message
    assert (out / "cover.txt").read_text() == "third\ntwo\none\n"
    assert not (out / "25.txt").exists()


def test_keep_reports_every_ineligible_id(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(_command(tmp_path, "one\nmissing\nred\nskip\nquiet\n"))
    assert error.value.code == 2
    message = capsys.readouterr().err
    for word in ("missing", "unknown", "red", "failed", "skip", "skipped", "quiet", "no request"):
        assert word in message
    assert not (tmp_path / "picks").exists()


def test_the_list_can_cover_everything_and_fill_remaining_places_by_cost(tmp_path: Path) -> None:
    cli.main([*_command(tmp_path, "wide\nthird\n"), "--report", "--budgets", "50", "75"])
    out = tmp_path / "picks"
    assert (out / "50.txt").read_text() == "wide\nthird\n"
    assert len((out / "75.txt").read_text().splitlines()) == 3
    limits = json.loads((out / "limits.json").read_text())["50%"]
    assert limits["tests_for_all"] == 2 and limits["families"]["status"]["minimum_loss"] == 0


def test_random_picks_match_exhaustive_search() -> None:
    rng = random.Random(39173)
    for _ in range(100):
        tests = [f"case{i}" for i in range(rng.randint(1, 8))]
        rng.shuffle(tests)
        calls = [
            Call(test, "GET", rng.choice(["/a", "/b", "/c", "/d", "/e"]), rng.choice([200, 201]))
            for test in tests
            for _ in range(rng.randint(1, 5))
        ]
        required = frozenset(rng.sample(tests, rng.randint(1, len(tests))))
        picker = SuitePicker(SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls), required_tests=required)
        size = rng.randint(len(required), len(tests))
        scores = [
            (len(subset), len(picker.traffic.of(list(subset)).items), sum(picker.requests[t] for t in subset))
            for n in range(len(required), len(tests) + 1)
            for subset in combinations(tests, n)
            if required.issubset(subset)
        ]
        cover = picker.pick(CoverBudget())
        assert required.issubset(cover.tests)
        assert cover.items.total() == len(picker.target.items)
        assert (len(cover.tests), cover.requests) == min(
            (n, cost) for n, items, cost in scores if items == len(picker.target.items)
        )
        pick = picker.pick(Budget(size / len(tests)))
        assert len(pick.tests) == size and required.issubset(pick.tests)
        assert (-pick.items.total(), pick.requests) == min((-items, cost) for n, items, cost in scores if n == size)


def test_keep_cannot_overwrite_its_input_or_reuse_an_old_pick_as_output(tmp_path: Path) -> None:
    args = _command(tmp_path, "one\n")
    out = tmp_path / "picks"
    out.mkdir()
    (out / "cover.txt").hardlink_to(tmp_path / "must.txt")
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2
    assert (tmp_path / "must.txt").read_text() == "one\n"


def test_blank_keep_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(_command(tmp_path, "\n   \n"))
    assert error.value.code == 2
    assert not (tmp_path / "picks").exists()


def test_no_keep_matches_the_old_solver_even_with_repeated_recorded_ids() -> None:
    recording = SuiteRecording(["a", "a", "b"], {"a": "passed", "b": "passed"}, [Call("a", "GET", "/a", 200)])
    picker = SuitePicker(recording)
    assert picker.pick(CoverBudget()).requests == 1
    assert picker.pick(Budget(1)).requests == 2
    with pytest.raises(ValueError, match="repeats a test id"):
        SuitePicker(recording, required_tests=frozenset({"a"}))


def test_keep_distinguishes_ids_that_differ_only_in_outer_spaces(tmp_path: Path) -> None:
    args = _command(tmp_path, "same \n")
    names = ["same", "same "]
    SuiteRecording(names, dict.fromkeys(names, "passed"), [Call(test, "GET", "/x", 200) for test in names]).save(
        tmp_path / "suite.jsonl"
    )
    cli.main([*args, "--budgets", "cover", "50"])
    for label in ("cover", "50"):
        assert (tmp_path / "picks" / f"{label}.txt").read_text() == "same \n"
