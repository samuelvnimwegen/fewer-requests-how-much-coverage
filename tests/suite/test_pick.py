import gzip
import json
import tracemalloc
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
        "no_requests": 1,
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


def test_cover_retains_each_distinct_path_with_the_same_status_and_body() -> None:
    paths = ["/files/a%2Fb", "/files/a/b", "/files/a/b/", "/files/a//b"]
    calls = [Call(path, "GET", path, 200) for path in paths]
    picker = SuitePicker(SuiteRecording(paths, dict.fromkeys(paths, "passed"), calls))
    assert picker.pick(CoverBudget()).tests == paths


def test_reduce_refuses_two_picks_that_would_write_the_same_file(tmp_path: Path) -> None:
    budgets = [Budget(0.4999999), Budget(0.5)]
    assert [budget.size(3) for budget in budgets] == [1, 2]
    with pytest.raises(ValueError, match="own label"):
        SuitePicker(_recording()).reduce([*budgets], tmp_path)
    assert not list(tmp_path.iterdir())


def test_shared_lookups_do_not_let_one_collection_cover_anothers_conflict() -> None:
    calls = [
        Call("setup", method, f"/{collection}{suffix}", status)
        for collection in ("books", "authors")
        for method, suffix, status in [("POST", "", 201), ("GET", "/1", 200), ("GET", "/slug/abc", 200)]
    ]
    calls += [Call(collection, "POST", f"/{collection}", 409) for collection in ("books", "authors")]
    tests = ["setup", "books", "authors"]
    recording = SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls)
    assert SuitePicker(recording).pick(CoverBudget()).tests == tests


def test_reduce_releases_large_answers_even_with_one_owner(tmp_path: Path) -> None:
    path = tmp_path / "large.jsonl"
    calls = [
        Call(
            "t", "GET", "/things", 200, answer_body=gzip.compress(json.dumps({"text": str(i) + "x" * 100_000}).encode())
        )
        for i in range(100)
    ]
    SuiteRecording(["t"], {"t": "passed"}, calls).save(path)
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    start, _ = tracemalloc.get_traced_memory()
    tracemalloc.reset_peak()
    try:
        cli.main(["reduce", "--recording", str(path), "--out", str(tmp_path / "out")])
        _, peak = tracemalloc.get_traced_memory()
    finally:
        if not tracing:
            tracemalloc.stop()
    assert peak - start < 5_000_000


def test_streamed_reports_match_grouped_calls_when_owners_alternate(tmp_path: Path) -> None:
    recording = _recording()
    recording.calls.extend(
        [
            Call("t::one", "POST", "/books", 201, b'{"type":"a"}', b'{"resourceId":7}'),
            Call("t::two", "POST", "/books", 201, b'{"type":"b"}', b'{"resourceId":7}'),
            Call("t::red", "GET", "/books", 500, answer_body=b'{"name":"books"}'),
            Call("t::one", "GET", "/books/7", 200, answer_body=b'{"type":"a"}'),
            Call("t::two", "GET", "/books/7", 200, answer_body=b'{"type":"b"}'),
        ]
    )
    path = tmp_path / "suite.jsonl"
    recording.save(path)
    expected, actual = tmp_path / "expected", tmp_path / "actual"
    picker = SuitePicker(SuiteRecording.load(path))
    assert picker.families(["t::one"])["readbacks"] == picker.families(["t::two"])["readbacks"] == 1
    picker.reduce([CoverBudget(), Budget(0.5)], expected, report=True)
    cli.main(["reduce", "--recording", str(path), "--out", str(actual), "--report", "--budgets", "cover", "50"])
    assert {file.name: file.read_bytes() for file in actual.iterdir()} == {
        file.name: file.read_bytes() for file in expected.iterdir()
    }


@pytest.mark.parametrize("change", ["truncate", "outcome", "during"])
def test_reduce_refuses_a_recording_that_changes_while_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    from lesstests.suite.layout import SuiteFile

    path, out = tmp_path / "suite.jsonl", tmp_path / "out"
    _recording().save(path)
    original = SuiteFile.__iter__
    passes = 0

    def changed(source: SuiteFile):
        nonlocal passes
        passes += 1
        if passes == 3 and change == "truncate":
            path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:2]))
        if passes == 2 and change == "outcome":
            path.write_bytes(path.read_bytes().replace(b'"t::wide": "passed"', b'"t::wide": "failed"'))
        for index, call in enumerate(original(source)):
            if change == "during" and passes == 1 and index == 0:
                path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:2]))
            yield call

    monkeypatch.setattr(SuiteFile, "__iter__", changed)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["reduce", "--recording", str(path), "--out", str(out)])
    assert stopped.value.code == 2
    assert not out.exists()


@pytest.mark.parametrize(
    "recording",
    [
        SuiteRecording(["quiet"], {"quiet": "passed"}, []),
        SuiteRecording(["red"], {"red": "failed"}, [Call("red", "GET", "/error", 500)]),
    ],
)
def test_reduce_refuses_an_empty_pool_and_retires_old_picks(
    tmp_path: Path, recording: SuiteRecording, capsys: pytest.CaptureFixture[str]
) -> None:
    source, out = tmp_path / "suite.jsonl", tmp_path / "out"
    args = ["reduce", "--recording", str(source), "--out", str(out), "--report"]
    _recording().save(source)
    cli.main([*args, "--budgets", "cover", "50"])
    personal = out / "notes.txt"
    personal.write_text("keep this")
    (out / "reduction.md").write_text("# REST API cover status\n")
    recording.save(source)
    capsys.readouterr()
    with pytest.raises(SystemExit) as stopped:
        cli.main(args)
    assert stopped.value.code == 1
    output = capsys.readouterr()
    assert output.out == ""
    notice = (
        "1 passing test with no recorded request stayed out of the pool and pick. "
        "Check the address if you expected API calls. 'quiet'\n"
        if recording.passed("quiet")
        else ""
    )
    assert output.err == notice + "No passing test has a request. Check the proxy address and the test marks.\n"
    assert list(out.iterdir()) == [personal]
    assert personal.read_text() == "keep this"


def test_empty_pool_never_writes_a_pick_in_a_fresh_folder(tmp_path: Path) -> None:
    source, out = tmp_path / "suite.jsonl", tmp_path / "out"
    SuiteRecording([], {}, []).save(source)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["reduce", "--recording", str(source), "--out", str(out)])
    assert stopped.value.code == 1
    assert not out.exists()


def test_empty_pool_leaves_unrelated_files_alone(tmp_path: Path) -> None:
    source = tmp_path / "suite.jsonl"
    SuiteRecording(["quiet"], {"quiet": "passed"}, []).save(source)
    files = [tmp_path / name for name in ("order.txt", "cover.txt", "reduction.json", "report.md")]
    for path in files:
        path.write_text("{}")
    with pytest.raises(SystemExit) as stopped:
        cli.main(["reduce", "--recording", str(source), "--out", str(tmp_path)])
    assert stopped.value.code == 1
    assert all(path.read_text() == "{}" for path in files)


@pytest.mark.parametrize(("count", "note"), [(0, ""), (1, "1 request belongs"), (2, "2 requests belong")])
def test_reduce_only_mentions_requests_outside_tests_when_recorded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], count: int, note: str
) -> None:
    recording = _recording()
    recording.unowned = count
    recording.save(tmp_path / "suite.jsonl")
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path / "pick")])
    output = capsys.readouterr().out
    extra = f"{note} to no test. Requests from suite setup run again with every pick.\n" if count else ""
    assert output == (
        "1 passing test with no recorded request stayed out of the pool and pick. "
        "Check the address if you expected API calls. 't::quiet'\n"
        "5 recorded tests, 3 in the pool with 5 requests and 4 items.\n"
        f"{extra}"
        "Even 100% of recorded traffic items can miss assertions.\n\n"
        "| Budget | Tests | Requests | Items |\n"
        "|---|---|---|---|\n"
        "| cover | 1 of 3 (33.3%) | 3 of 5 (60.0%) | 4 of 4 (100.0%) |\n\n"
    )


def test_reduce_decodes_each_line_only_once_when_the_calls_fit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "suite.jsonl"
    recording = _recording()
    recording.calls.append(Call("t::one", "POST", "/x", 201, b"y" * 8000, b'{"value":3}'))
    recording.save(path)
    original = Call.from_dict
    seen = []

    def decode(raw: dict[str, object]) -> Call:
        call = original(raw)
        seen.append(call)
        return call

    monkeypatch.setattr(Call, "from_dict", staticmethod(decode))
    cli.main(["reduce", "--recording", str(path), "--out", str(tmp_path / "out"), "--report"])
    assert seen == recording.calls


def test_repeated_calls_keep_their_own_readbacks_and_modes() -> None:
    tests = ["create", "read", "other"]
    calls = [
        Call("create", "POST", "/books", 201, b'{"type":"a"}', b'{"resourceId":7}'),
        Call("read", "GET", "/books/7", 200, answer_body=b'{"type":"a"}'),
        Call("create", "GET", "/books/7", 200, answer_body=b'{"type":"a"}'),
        Call("other", "POST", "/books", 201, b'{"type":"b"}', b'{"resourceId":7}'),
        Call("other", "GET", "/books/7", 200, answer_body=b'{"type":"a"}'),
    ]
    picker = SuitePicker(SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls))
    assert picker.families(["create"])["readbacks"] == 1
    assert picker.families(["read", "other"])["readbacks"] == 0
    assert picker.families(tests)["modes"] == 2


def test_cached_calls_restore_original_bytes_and_counts(tmp_path: Path) -> None:
    from lesstests.suite.layout import SuiteFile

    path = tmp_path / "suite.jsonl"
    data = gzip.compress(b"text") + bytes(range(256)) * 20
    calls = [
        Call("t", "POST", "/books", 200, request, answer)
        for request, answer in ((data, b""), (b"x", data), (data, data))
    ]
    recording = SuiteRecording(["t"], {"t": "passed"}, calls)
    recording.save(path)
    with path.open(encoding="utf-8") as file:
        source = SuiteFile(file, remember=True)
        for _ in range(3):
            assert list(source) == calls
            assert source.requests == recording.requests


def test_call_cache_discards_a_partial_pass_when_the_limit_is_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import StringIO

    from lesstests.suite.layout import SuiteFile

    call = Call("t", "POST", "/books", 200, answer_body=b"x" * 4096)
    count = 0

    def decode(raw: dict[str, object]) -> Call:
        nonlocal count
        count += 1
        return call

    monkeypatch.setattr(Call, "from_dict", staticmethod(decode))
    head = json.dumps({"tests": ["t"], "outcomes": {"t": "passed"}})
    source = SuiteFile(StringIO(head + "\n" + "{}\n" * 4097), remember=True)
    for index in range(1, 4):
        assert list(source) == [call] * 4097
        assert source.requests == {"t": 4097}
        assert count == index * 4097


def test_no_more_compression_after_an_incompressible_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import random
    import zlib

    from lesstests.suite.layout import SuiteFile

    path = tmp_path / "suite.jsonl"
    data = random.Random(822).randbytes(40_000)
    calls = [Call("t", "GET", "/books", 200, answer_body=data)] * 8
    SuiteRecording(["t"], {"t": "passed"}, calls).save(path)
    original = zlib.compress
    attempts = 0

    def compress(body: bytes, level: int, wbits: int) -> bytes:
        nonlocal attempts
        attempts += 1
        return original(body, level, wbits)

    monkeypatch.setattr(zlib, "compress", compress)
    with path.open(encoding="utf-8") as file:
        source = SuiteFile(file, remember=True)
        for _ in range(3):
            assert list(source) == calls
    assert attempts == 1


def test_cached_passes_recheck_the_count_with_the_same_counter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.suite.layout import SuiteFile

    path = tmp_path / "suite.jsonl"
    recording = _recording()
    recording.save(path)
    checked = []
    original = SuiteRecording.check_count

    def check(head, actual):
        checked.append(actual)
        original(head, actual)

    monkeypatch.setattr(SuiteRecording, "check_count", staticmethod(check))
    with path.open(encoding="utf-8") as file:
        source = SuiteFile(file, remember=True)
        counts = source.requests
        for _ in range(3):
            assert list(source) == recording.calls
            assert source.requests is counts
    assert checked == [len(recording.calls)] * 3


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


def test_reduce_excludes_a_second_writer_until_the_report_is_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite import pick

    pytest.importorskip("fcntl")
    picker = SuitePicker(_recording())
    write = pick.write_private
    attempted = False

    def overlap(path: Path, contents: str) -> None:
        nonlocal attempted
        write(path, contents)
        if path.name == "cover.txt" and not attempted:
            attempted = True
            with pytest.raises(ValueError, match="already writing"):
                picker.reduce([Budget(0.5)], tmp_path)

    monkeypatch.setattr(pick, "write_private", overlap)
    picker.reduce([CoverBudget()], tmp_path, report=True)
    assert attempted
    assert (tmp_path / "cover.txt").is_file()
    picker.reduce([Budget(0.5)], tmp_path)
    assert not (tmp_path / "cover.txt").exists()


def test_reduce_still_works_without_fcntl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy
    import sys

    from lesstests import previous

    monkeypatch.setitem(sys.modules, "fcntl", None)
    runpy.run_path(previous.__file__)
    SuitePicker(_recording()).reduce([CoverBudget()], tmp_path)
    assert (tmp_path / "cover.txt").is_file()


@pytest.mark.parametrize("reason", ["ENOTSUP", "ENOLCK"])
def test_reduce_still_works_without_directory_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    import errno

    def unsupported(descriptor: int, flags: int) -> None:
        raise OSError(getattr(errno, reason), "Directory locking unavailable")

    monkeypatch.setattr(pytest.importorskip("fcntl"), "flock", unsupported)
    SuitePicker(_recording()).reduce([CoverBudget()], tmp_path)
    assert (tmp_path / "cover.txt").is_file()
