import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.select.selection import Budget, CoverBudget
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import ReductionReport, SuitePicker


def _recording() -> SuiteRecording:
    """Four tests: `wide` reaches what `one` and `two` reach, with more requests than either alone."""
    calls = [
        Call("t::one", "GET", "/a", 200),
        Call("t::two", "GET", "/b", 200),
        Call("t::wide", "GET", "/a", 200),
        Call("t::wide", "GET", "/b", 200),
        Call("t::wide", "GET", "/b", 200),
        Call("t::red", "GET", "/c", 500),
    ]
    tests = ["t::wide", "t::two", "t::one", "t::red", "t::quiet"]
    outcomes = {"t::one": "passed", "t::two": "passed", "t::wide": "passed", "t::red": "failed", "t::quiet": "passed"}
    return SuiteRecording(tests, outcomes, calls, 2)


def test_the_pool_leaves_out_a_failed_test_and_a_test_with_no_request() -> None:
    """Requirement: Only a passed test that owns a request may be picked."""
    picker = SuitePicker(_recording())
    assert picker.tests == ["t::one", "t::two", "t::wide"]
    assert all(item[1] != "GET /c" for item in picker.target.items)


def test_the_cover_keeps_every_item_with_the_fewest_tests() -> None:
    """Requirement: One test that reaches everything beats two tests with fewer requests."""
    pick = SuitePicker(_recording()).pick(CoverBudget())
    assert (pick.budget, pick.tests, pick.requests) == ("cover", ["t::wide"], 3)
    assert pick.items == {"operation": 2, "status": 2}


def test_covers_of_one_size_tie_on_the_fewest_requests() -> None:
    """Requirement: Among the smallest covers, the one with the fewest requests wins."""
    calls = [Call("t::long", "GET", "/a", 200), Call("t::long", "GET", "/a", 200), Call("t::short", "GET", "/a", 200)]
    recording = SuiteRecording(["t::long", "t::short"], {"t::long": "passed", "t::short": "passed"}, calls)
    assert SuitePicker(recording).pick(CoverBudget()).tests == ["t::short"]


def test_a_budget_keeps_its_share_of_the_pool_with_the_most_items() -> None:
    """Requirement: A third of three tests is one test, the one that reaches the most."""
    pick = SuitePicker(_recording()).pick(Budget(1 / 3))
    assert (pick.tests, pick.requests) == (["t::wide"], 3)


def test_a_pick_is_listed_in_run_order() -> None:
    """Requirement: The list can go to the runner as it is, so it follows the recorded order."""
    assert SuitePicker(_recording()).pick(Budget(1.0)).tests == ["t::wide", "t::two", "t::one"]


def test_a_pool_with_no_test_gives_an_empty_pick() -> None:
    """Requirement: A recording where nothing passed stops no selector."""
    picker = SuitePicker(SuiteRecording(["a"], {"a": "failed"}, [Call("a", "GET", "/", 500)]))
    assert picker.pick(CoverBudget()).tests == []
    assert picker.pick(Budget(0.5)).tests == []


def test_reduce_writes_one_list_per_budget_and_a_summary(tmp_path: Path) -> None:
    """Requirement: Every budget gets a file of test ids, and the summary counts what was left out."""
    summary = SuitePicker(_recording()).reduce([CoverBudget(), Budget(1.0)], tmp_path / "out")
    assert (tmp_path / "out" / "cover.txt").read_text() == "t::wide\n"
    assert (tmp_path / "out" / "100.txt").read_text() == "t::wide\nt::two\nt::one\n"
    assert (tmp_path / "out" / "order.txt").read_text() == "t::wide\nt::two\nt::one\nt::red\nt::quiet\n"
    assert summary == json.loads((tmp_path / "out" / "reduction.json").read_text())
    assert summary == {
        "tests": 5,
        "pool": 3,
        "not_passed": 1,
        "requests": 6,
        "pool_requests": 5,
        "unowned": 2,
        "items": {"operation": 2, "status": 2},
        "picks": {
            "cover": {"tests": 1, "requests": 3, "items": {"operation": 2, "status": 2}},
            "100%": {"tests": 3, "requests": 5, "items": {"operation": 2, "status": 2}},
        },
    }


def test_the_report_shows_shares_of_the_pool() -> None:
    """Requirement: Each row gives tests, requests and items as a count and a share of the pool."""
    report = ReductionReport(
        {
            "tests": 5,
            "pool": 3,
            "pool_requests": 5,
            "items": {"operation": 2, "status": 2},
            "picks": {"cover": {"tests": 1, "requests": 3, "items": {"operation": 2, "status": 1}}},
        }
    ).markdown()
    assert "5 recorded tests, 3 in the pool with 5 requests and 4 items." in report
    assert "| cover | 1 of 3 (33.3%) | 3 of 5 (60.0%) | 3 of 4 (75.0%) |" in report


def test_the_reduce_command_defaults_to_the_cover(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: `reduce` reads the layout file, writes the cover list and prints the table."""
    _recording().save(tmp_path / "suite.jsonl")
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path / "out")])
    assert (tmp_path / "out" / "cover.txt").read_text() == "t::wide\n"
    assert "| cover | 1 of 3 (33.3%) |" in capsys.readouterr().out


def test_the_reduce_command_takes_percentages(tmp_path: Path) -> None:
    """Requirement: Budgets are read as in `select`."""
    _recording().save(tmp_path / "suite.jsonl")
    args = ["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path / "out")]
    cli.main([*args, "--budgets", "cover", "100"])
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == [
        "100.txt",
        "cover.txt",
        "order.txt",
        "reduction.json",
    ]


def test_reduce_accepts_percent_signs_without_changing_lists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _recording().save(tmp_path / "suite.jsonl")
    args = ["reduce", "--recording", str(tmp_path / "suite.jsonl")]
    outputs = []
    for suffix in ("", "%"):
        out = tmp_path / ("signed" if suffix else "plain")
        cli.main([*args, "--out", str(out), "--budgets", "cover", f"60{suffix}", f"12.5{suffix}", f"100{suffix}"])
        outputs.append({file.name: file.read_bytes() for file in out.iterdir()})
        assert capsys.readouterr().err == ""
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("number", ["0.6", "0.6%"])
def test_a_small_budget_warns_and_keeps_its_size(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], number: str
) -> None:
    _recording().save(tmp_path / "suite.jsonl")
    out = tmp_path / "pick"
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(out), "--budgets", number])
    streams = capsys.readouterr()
    assert streams.err == "0.6 means 0.6 percent. For 60 percent use 60.\n"
    assert "| 0.6% | 1 of 3" in streams.out
    assert (out / "0.6.txt").read_text() == "t::wide\n"


@pytest.mark.parametrize("value", ["0%", "-1%", "101%", "50%%", "cover%", "%", "nan%", "inf%"])
def test_only_valid_percentages_can_have_a_suffix(value: str) -> None:
    with pytest.raises(ValueError):
        cli.SelectCommand.budget(value)


def test_one_percent_does_not_warn(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.SelectCommand.budget("1") == Budget(0.01)
    assert cli.SelectCommand.budget("1%") == Budget(0.01)
    assert capsys.readouterr().err == ""
