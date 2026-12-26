import json
from itertools import combinations
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.select.selection import Budget, CoverBudget
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker


def _suite() -> SuiteRecording:
    calls = [
        Call("one", "GET", "/pets/1", 200),
        Call("one", "GET", "/pets/2", 200),
        Call("two", "GET", "/pets/3", 404),
        Call("both", "GET", "/pets/4", 200),
        Call("both", "GET", "/pets/5", 404),
        Call("write", "POST", "/pets?dryRun=true", 201, b'{"a":1,"b":2,"c":3}'),
        Call("red", "GET", "/error", 500),
    ]
    outcomes = dict.fromkeys(["one", "two", "both", "write", "quiet"], "passed")
    outcomes.update(red="failed", skip="skipped")
    return SuiteRecording(list(outcomes), outcomes, calls, 3)


def test_reports_use_exact_picks_and_keep_the_original_files(tmp_path: Path) -> None:
    recording = tmp_path / "suite.jsonl"
    _suite().save(recording)
    args = ["reduce", "--recording", str(recording), "--budgets", "cover", "25", "100", "--out"]
    cli.main([*args, str(tmp_path / "usual")])
    out = tmp_path / "report"
    cli.main([*args, str(out), "--report"])
    for file in (tmp_path / "usual").iterdir():
        assert file.read_bytes() == (out / file.name).read_bytes()
    text = (out / "report.md").read_text()
    assert "7 recorded tests" in text
    assert "2 of 4" in text and "3 of 6" in text
    assert "miss bugs" in text
    assert "| red | failed | 1 |" in text and "| skip | skipped | 0 |" in text
    assert "| quiet | passed | 0 |" in text
    assert text.count("| one | GET /pets/{id} | 200 | both |") == 1
    assert "| two | GET /pets/{id} | 404 | both |" in text
    assert "| one | GET /pets/{id} | 200 | Lost |" in text
    assert "| write | Query parameter | POST /pets | dryRun |" in text
    assert "| Operation and status | GET /pets/{id} | 404 |" in text
    assert "| Operation and status | 3 | 2 | 1 | 2 |" in text
    assert "No tests dropped" in text
    assert "GET /error" not in text
    html = (out / "report.html").read_text()
    assert "<table>" in html and "GET /pets/{id}" in html and "miss bugs" in html


def test_reports_escape_runner_and_traffic_text(tmp_path: Path) -> None:
    name = "bad|name\\x`<img src=x>\n# forged"
    recording = SuiteRecording([name], {name: "passed"}, [Call(name, "GET", "/%3Cscript%3E", 200)])
    SuitePicker(recording).reduce([CoverBudget()], tmp_path, report=True)
    for file in ("report.md", "report.html"):
        text = (tmp_path / file).read_text()
        assert "<script>" not in text and "<img" not in text and "\n# forged" not in text
        assert "&lt;img" in text and "&lt;script&gt;" in text


def test_empty_pool_still_explains_the_exclusions(tmp_path: Path) -> None:
    recording = SuiteRecording(["red"], {"red": "failed"}, [Call("red", "GET", "/error", 500)])
    SuitePicker(recording).reduce([CoverBudget(), Budget(0.5)], tmp_path, report=True)
    text = (tmp_path / "report.md").read_text()
    assert "| red | failed | 1 |" in text and "0 of 0" in text


def test_budget_limits_match_every_subset_and_distinguish_avoidable_losses(tmp_path: Path) -> None:
    picker = SuitePicker(_suite())
    budgets = [Budget(share) for share in (0.25, 0.5, 0.75, 1)]
    picker.reduce([*budgets], tmp_path, report=True)
    limits = json.loads((tmp_path / "limits.json").read_text())
    target = picker.target.items
    by_size = {
        size: [picker.traffic.of(list(subset)).items for subset in combinations(picker.tests, size)]
        for size in range(len(picker.tests) + 1)
    }
    for budget in budgets:
        row = limits[budget.label]
        chosen = (tmp_path / f"{budget.label[:-1]}.txt").read_text().splitlines()
        assert row["tests"] == len(chosen)
        assert row["tests_for_all"] == min(size for size, subsets in by_size.items() if target in subsets)
        lost = target - picker.traffic.of(chosen).items
        assert row["lost_items"] == [list(item) for item in sorted(lost)]
        for family, numbers in row["families"].items():
            items = {item for item in target if item[0] == family}
            assert numbers["total"] == len(items)
            assert numbers["tests_for_all"] == min(
                size for size, subsets in by_size.items() if any(items <= subset for subset in subsets)
            )
            assert numbers["minimum_loss"] == min(len(items - subset) for subset in by_size[len(chosen)])
            assert numbers["lost"] == len(items & lost)
    assert limits["25%"]["families"]["status"] == {"total": 3, "tests_for_all": 2, "minimum_loss": 1, "lost": 2}


def test_cover_report_replaces_previous_budget_limits(tmp_path: Path) -> None:
    SuitePicker(_suite()).reduce([Budget(0.25)], tmp_path, report=True)
    limits = tmp_path / "limits.json"
    assert "25%" in json.loads(limits.read_text())
    other = SuiteRecording(["new"], {"new": "passed"}, [Call("new", "GET", "/other", 200)])
    SuitePicker(other).reduce([CoverBudget()], tmp_path, report=True)
    assert json.loads(limits.read_text()) == {}


def test_reduce_retires_only_old_picks_and_its_own_report(tmp_path: Path) -> None:
    picker = SuitePicker(_suite())
    picker.reduce([Budget(0.5), Budget(0.125), Budget(1e-8)], tmp_path, report=True)
    (tmp_path / "75.txt").write_text("unrelated\n")
    picker.reduce([CoverBudget()], tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["75.txt", "cover.txt", "order.txt", "reduction.json"]
    assert (tmp_path / "75.txt").read_text() == "unrelated\n"
    picker.reduce([Budget(0.5)], tmp_path)
    assert not (tmp_path / "cover.txt").exists()


def test_reduce_does_not_treat_arbitrary_summary_entries_as_paths(tmp_path: Path) -> None:
    out = tmp_path / "picks"
    picker = SuitePicker(_suite())
    summary = picker.reduce([Budget(0.5)], out)
    summary["picks"]["../private%"] = summary["picks"]["50%"]
    (out / "reduction.json").write_text(json.dumps(summary))
    (tmp_path / "private.txt").write_text("private\n")
    (out / "report.md").write_text("notes\n")
    picker.reduce([CoverBudget()], out)
    assert (tmp_path / "private.txt").read_text() == "private\n"
    assert (out / "report.md").read_text() == "notes\n"


def test_reduce_names_a_broken_summary_and_keeps_the_old_files(tmp_path: Path) -> None:
    picker = SuitePicker(_suite())
    picker.reduce([Budget(0.5)], tmp_path)
    (tmp_path / "reduction.json").write_text('{"pi')
    with pytest.raises(ValueError, match=r"reduction\.json of an earlier run"):
        picker.reduce([CoverBudget()], tmp_path)
    assert (tmp_path / "50.txt").exists()
    assert not (tmp_path / "cover.txt").exists()


def test_reports_show_undecodable_query_bytes_and_keep_the_exact_items(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = [
        Call("a", "GET", "/x?%FF=1", 200),
        Call("b", "GET", "/x?%FE=1", 200),
        Call("c", "GET", "/x?command=%FD", 200),
    ]
    recording = SuiteRecording(list("abc"), dict.fromkeys("abc", "passed"), calls)
    path, out = tmp_path / "suite.jsonl", tmp_path / "out"
    recording.save(path)
    cli.main(["reduce", "--recording", str(path), "--out", str(out), "--budgets", "cover", "34", "--report"])
    assert "3 of 3" in capsys.readouterr().out
    for name in ("report.md", "report.html"):
        text = (out / name).read_text(encoding="utf-8")
        for escaped in (r"\udcff", r"\udcfe", r"\udcfd"):
            assert escaped in text
    summary = json.loads((out / "reduction.json").read_text(encoding="utf-8"))
    assert summary["items"]["parameter"] == 3
    assert summary["items"]["commands"] == 1
    lost = json.loads((out / "limits.json").read_text(encoding="utf-8"))["34%"]["lost_items"]
    assert lost == [["parameter", "GET /x", "\udcfe"], ["parameter", "GET /x", "\udcff"]]


def test_a_shared_login_can_move_when_the_first_test_is_dropped(tmp_path: Path) -> None:
    calls = [
        Call("first", "POST", "/login", 200),
        Call("first", "GET", "/pets", 200),
        Call("second", "GET", "/pets?detail=1", 200, answer_body=b'{"name":"Sam","age":2}'),
    ]
    recording = SuiteRecording(["first", "second"], {"first": "passed", "second": "passed"}, calls)
    summary = SuitePicker(recording).reduce([Budget(0.5)], tmp_path, report=True)
    assert (tmp_path / "50.txt").read_text() == "second\n"
    assert summary["picks"]["50%"]["requests"] == 1
    for name in ("report.md", "report.html"):
        text = (tmp_path / name).read_text()
        assert "shared login" in text
        assert "more requests" in text
        assert "In the recording" in text


def test_full_item_coverage_explains_the_limit_of_the_proxy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source, pick = tmp_path / "suite.jsonl", tmp_path / "pick"
    _suite().save(source)
    cli.main(["reduce", "--recording", str(source), "--out", str(pick), "--report"])
    output = capsys.readouterr().out
    assert "100.0%" in output
    for report in [output, (pick / "report.md").read_text(), (pick / "report.html").read_text()]:
        assert "recorded traffic items" in report and "assertions" in report


def test_readable_reports_are_private_even_when_replacing_a_public_copy(tmp_path: Path) -> None:
    for name in ("report.md", "report.html"):
        (tmp_path / name).write_text("old")
        (tmp_path / name).chmod(0o644)
    SuitePicker(_suite()).reduce([CoverBudget()], tmp_path, report=True)
    for name in ("report.md", "report.html"):
        assert (tmp_path / name).stat().st_mode & 0o777 == 0o600


def test_report_shows_how_to_check_the_pick_before_long_tables(tmp_path: Path) -> None:
    SuitePicker(_suite()).reduce([CoverBudget()], tmp_path, report=True)
    for name in ("report.md", "report.html"):
        top = (tmp_path / name).read_text().split("Tests outside the pool")[0]
        assert "lesstests why" in top and "lesstests repair" in top
