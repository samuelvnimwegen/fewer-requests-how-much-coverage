import json
import time
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.request_breakdown.classify_requests import RequestBreakdown
from lesstests.request_breakdown.execution_intervals import ExecutionInterval, ExecutionIntervalFile, ExecutionPhase
from lesstests.subject.java import JavaTest, Outcome

MS = 1_000_000
BEFORE = ExecutionInterval(
    ExecutionPhase.BEFORE_TEST, "Ext#beforeEach", "pkg.A.t1", "pkg.A", 100 * MS, 200 * MS, "main"
)
BODY = ExecutionInterval(ExecutionPhase.BODY, "", "pkg.A.t1", "pkg.A", 200 * MS, 300 * MS, "main")
AFTER = ExecutionInterval(ExecutionPhase.AFTER_TEST, "A#cleanup", "pkg.A.t1", "pkg.A", 300 * MS, 400 * MS, "main")
SHARED = ExecutionInterval(ExecutionPhase.SHARED, "A#setupAll", "", "pkg.A", 0, 90 * MS, "main")

# A nested fixture: the module fixture sets up inside the first function fixture of the test.
INNER = ExecutionInterval(ExecutionPhase.SHARED, "conftest:collection", "", "pkg.A", 120 * MS, 150 * MS, "main")


def _exchange(at_ms: float, path: str = "/x") -> Exchange:
    request = HttpRequest("GET", path, Headers(), Body())
    return Exchange(request, HttpResponse(200, "OK", Headers(), Body()), round(at_ms * MS))


def _at_ns(at: int) -> Exchange:
    return Exchange(HttpRequest("GET", "/", Headers(), Body()), HttpResponse(200, "OK", Headers(), Body()), at)


def test_each_exchange_goes_to_the_innermost_open_frame() -> None:
    frames = [BEFORE, BODY, AFTER, SHARED, INNER]
    times = [50, 110, 130, 250, 350, 450]
    split = RequestBreakdown.join(frames, [_exchange(at) for at in times])
    assert [placed.place for placed in split.placed] == [
        "shared",
        "before-test",
        "shared",
        "body",
        "after-test",
        "outside",
    ]
    assert split.placed[2].frame == INNER
    assert split.by_place() == {"body": 1, "before-test": 1, "after-test": 1, "shared": 2, "outside": 1}
    assert split.hook_share == pytest.approx(2 / 6)


def test_a_request_at_a_shared_edge_goes_to_the_frame_that_started_last() -> None:
    split = RequestBreakdown.join([BEFORE, BODY], [_exchange(200)])
    assert split.placed[0].frame == BODY


def test_requests_close_to_an_edge_are_counted() -> None:
    split = RequestBreakdown.join([BODY], [_exchange(203), _exchange(250), _exchange(296)], margin_ns=5 * MS)
    assert [placed.near_edge for placed in split.placed] == [True, False, True]
    assert split.near_edge == 2


def test_hooks_count_calls_and_requests_and_name_the_candidates() -> None:
    second = ExecutionInterval(ExecutionPhase.BEFORE_TEST, "Ext#beforeEach", "pkg.A.t2", "pkg.A", 500 * MS, 600 * MS)
    quiet = ExecutionInterval(ExecutionPhase.AFTER_TEST, "Ext#afterEach", "pkg.A.t2", "pkg.A", 600 * MS, 700 * MS)
    split = RequestBreakdown.join(
        [BEFORE, BODY, AFTER, SHARED, second, quiet], [_exchange(at) for at in (50, 150, 550)]
    )
    uses = {(use.kind, use.hook): (use.calls, use.requests, use.candidate) for use in split.hooks()}
    assert uses == {
        (ExecutionPhase.BEFORE_TEST, "Ext#beforeEach"): (2, 2, True),
        (ExecutionPhase.SHARED, "A#setupAll"): (1, 1, False),
        (ExecutionPhase.AFTER_TEST, "A#cleanup"): (1, 0, False),
        (ExecutionPhase.AFTER_TEST, "Ext#afterEach"): (1, 0, False),
    }
    data = split.to_dict()
    assert [candidate["hook"] for candidate in data["candidates"]] == ["Ext#beforeEach"]
    assert data["requests"] == 3
    assert split.report().endswith("sent at least one request: 1")


def test_an_exchange_without_a_time_stops_the_join() -> None:
    untimed = Exchange(HttpRequest("GET", "/", Headers(), Body()), HttpResponse(200, "", Headers(), Body()))
    with pytest.raises(ValueError, match="1 exchanges have no time"):
        RequestBreakdown.join([BODY], [untimed])


def test_an_empty_recording_has_no_share() -> None:
    split = RequestBreakdown.join([BODY], [])
    assert split.hook_share == 0.0
    assert split.by_place()["outside"] == 0


def test_the_frame_file_round_trips_and_names_a_bad_line(tmp_path: Path) -> None:
    path = tmp_path / "frames.jsonl"
    ExecutionIntervalFile(path).write([BEFORE, BODY])
    assert ExecutionIntervalFile(path).read() == [BEFORE, BODY]
    plain = '"hook": "", "test": "", "group": ""'
    path.write_text(path.read_text() + f'\n{{"kind": "body", {plain}, "start_ns": 5, "end_ns": 4}}\n')
    with pytest.raises(ValueError, match="frames.jsonl:4: not a frame: frame ends before it starts"):
        ExecutionIntervalFile(path).read()
    path.write_text(f'{{"kind": "teardown", {plain}, "start_ns": 1, "end_ns": 2}}\n')
    with pytest.raises(ValueError, match="frames.jsonl:1"):
        ExecutionIntervalFile(path).read()
    path.write_text('{"kind": "body", "hook": "", "test": "", "group": "", "start_ns": 1, "end_ns": 2, "more": 1}\n')
    with pytest.raises(ValueError, match="frames.jsonl:1"):
        ExecutionIntervalFile(path).read()


def test_the_exchange_keeps_its_time_through_json() -> None:
    timed = _exchange(7)
    assert Exchange.from_dict(json.loads(json.dumps(timed.to_dict()))).sent_ns == 7 * MS
    untimed = Exchange(timed.request, timed.response)
    assert "sent_ns" not in untimed.to_dict()

    # The time is no part of what makes two exchanges the same.
    assert untimed == timed


def _recording(folder: Path, times: list[float]) -> Recording:
    recording = Recording(folder)
    exchanges = [_exchange(at) for at in times]
    recording.save(RecordedTest(JavaTest("pkg.A", "t1"), Outcome.PASSED, 1.0, exchanges))
    ExecutionIntervalFile(folder / "frames.jsonl").write([BEFORE, BODY, AFTER])
    return recording


def test_the_hooks_command_prints_and_saves_the_split(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    recording = _recording(tmp_path / "rec", [150, 250, 260])
    out = tmp_path / "split.json"
    cli.main(["hooks", "--recording", str(recording.folder), "--out", str(out)])
    printed = capsys.readouterr().out
    assert "Hooks around a test sent 33.3% of all requests." in printed
    assert "Ext#beforeEach  candidate" in printed
    assert json.loads(out.read_text())["places"]["body"] == 2


def test_the_hooks_command_stops_without_frames(tmp_path: Path) -> None:
    recording = _recording(tmp_path / "rec", [150])
    with pytest.raises(SystemExit, match="other.jsonl"):
        cli.main(["hooks", "--recording", str(recording.folder), "--frames", str(tmp_path / "other.jsonl")])


def test_the_hooks_command_refuses_to_write_over_its_inputs(tmp_path: Path) -> None:
    """Review point 1."""
    recording = _recording(tmp_path / "rec", [150])
    frames = recording.folder / "frames.jsonl"
    kept = frames.read_text()
    record = next(recording.tests_folder.glob("*.json"))
    for target in (frames, record, recording.folder / "tests" / ".." / "frames.jsonl"):
        with pytest.raises(SystemExit, match="input"):
            cli.main(["hooks", "--recording", str(recording.folder), "--out", str(target)])
    assert frames.read_text() == kept


def test_the_join_stays_fast_when_many_frames_nest() -> None:
    """Review point 8: thousands of nested open frames once took seconds."""
    count = 20_000
    frames = [ExecutionInterval(ExecutionPhase.SHARED, f"h{at}", "", "g", at, 4 * count - at) for at in range(count)]
    exchanges = [_at_ns(count + at) for at in range(count)]
    started = time.perf_counter()
    split = RequestBreakdown.join(frames, exchanges)
    assert time.perf_counter() - started < 2
    assert split.placed[0].frame == frames[-1]


def test_a_frame_holds_its_start_but_not_its_end() -> None:
    """Review point 9."""
    body = ExecutionInterval(ExecutionPhase.BODY, "", "pkg.A.t1", "pkg.A", 10, 20)
    empty = ExecutionInterval(ExecutionPhase.AFTER_TEST, "A#after", "pkg.A.t1", "pkg.A", 20, 20)
    split = RequestBreakdown.join([body, empty], [_at_ns(9), _at_ns(10)])
    assert [placed.place for placed in split.placed] == ["outside", "body"]
    split = RequestBreakdown.join([body, empty], [_at_ns(20)], margin_ns=0)
    assert split.placed[0].place == "outside"
    assert split.near_edge == 1


@pytest.mark.parametrize(
    "change",
    [{"start_ns": 10.95}, {"start_ns": True}, {"hook": []}, {"thread": 3}, {"group": None}],
)
def test_the_reader_refuses_fields_of_the_wrong_type(tmp_path: Path, change: dict[str, object]) -> None:
    """Review point 11."""
    path = tmp_path / "frames.jsonl"
    path.write_text(json.dumps(BODY.to_dict() | change) + "\n")
    with pytest.raises(ValueError, match="frames.jsonl:1"):
        ExecutionIntervalFile(path).read()


def test_a_time_that_is_no_whole_number_names_the_record(tmp_path: Path) -> None:
    """Review point 11."""
    recording = _recording(tmp_path / "rec", [150])
    record = next(recording.tests_folder.glob("*.json"))
    raw = json.loads(record.read_text())
    raw["exchanges"][0]["sent_ns"] = "150"
    record.write_text(json.dumps(raw))
    with pytest.raises(SystemExit, match=r"pkg\.A\.t1\.json"):
        cli.main(["hooks", "--recording", str(recording.folder)])


@pytest.mark.parametrize("margin", ["-1", "inf", "1e303"])
def test_the_hooks_command_refuses_a_bad_margin(tmp_path: Path, margin: str) -> None:
    """Review point 12 and finding 7: each of these once got through or gave a traceback."""
    recording = _recording(tmp_path / "rec", [150])
    with pytest.raises(SystemExit) as stopped:
        cli.main(["hooks", "--recording", str(recording.folder), f"--margin-ms={margin}"])
    assert stopped.value.code == 2


def test_the_hooks_command_refuses_a_missing_recording_and_a_missing_folder(tmp_path: Path) -> None:
    """Review point 12."""
    recording = _recording(tmp_path / "rec", [150])
    frames = str(recording.folder / "frames.jsonl")
    with pytest.raises(SystemExit, match="no recorded tests"):
        cli.main(["hooks", "--recording", str(tmp_path / "missing"), "--frames", frames])
    with pytest.raises(SystemExit, match="nowhere"):
        cli.main(["hooks", "--recording", str(recording.folder), "--out", str(tmp_path / "nowhere" / "a.json")])


def test_an_exact_tie_does_not_depend_on_the_file_order() -> None:
    """Review point 13."""
    body = ExecutionInterval(ExecutionPhase.BODY, "", "pkg.A.t1", "pkg.A", 10, 20, "main")
    hook = ExecutionInterval(ExecutionPhase.BEFORE_TEST, "A#before", "pkg.A.t1", "pkg.A", 10, 20, "worker")
    exchange = _at_ns(15)
    assert RequestBreakdown.join([body, hook], [exchange]).placed[0].frame == body
    assert RequestBreakdown.join([hook, body], [exchange]).placed[0].frame == body


def test_the_share_keeps_its_precision() -> None:
    """Review point 13."""
    split = RequestBreakdown.join([BEFORE, BODY], [_exchange(at) for at in (150, 250, 260)])
    assert split.to_dict()["hook_share"] == 1 / 3


def test_the_hooks_command_refuses_a_link_to_an_input_and_the_metadata(tmp_path: Path) -> None:
    """Review round 2, finding 1."""
    recording = _recording(tmp_path / "rec", [150])
    recording.write_meta({"subject": "petstore"})
    frames = recording.folder / "frames.jsonl"
    outside = tmp_path / "outside.json"
    record = next(recording.tests_folder.glob("*.json"))
    record.rename(outside)
    record.symlink_to(outside)
    hard = tmp_path / "hard.jsonl"
    hard.hardlink_to(frames)
    kept = [path.read_bytes() for path in (frames, outside, recording.folder / "meta.json")]
    for target in (hard, outside, recording.folder / "meta.json", recording.tests_folder / "new.json"):
        with pytest.raises(SystemExit, match="input"):
            cli.main(["hooks", "--recording", str(recording.folder), "--out", str(target)])
    assert [path.read_bytes() for path in (frames, outside, recording.folder / "meta.json")] == kept


def test_the_hooks_command_writes_next_to_its_inputs_and_refuses_odd_targets(tmp_path: Path) -> None:
    """Review round 2, finding 7."""
    recording = _recording(tmp_path / "rec", [150])
    cli.main(["hooks", "--recording", str(recording.folder), "--out", str(recording.tests_folder / "report.txt")])
    assert json.loads((recording.tests_folder / "report.txt").read_text())["requests"] == 1
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    for target in (tmp_path, loop / "a.json"):
        with pytest.raises(SystemExit):
            cli.main(["hooks", "--recording", str(recording.folder), "--out", str(target)])


def test_a_bad_exchange_time_names_its_index(tmp_path: Path) -> None:
    """Review round 2, what point 11 left open."""
    recording = _recording(tmp_path / "rec", [150, 250])
    record = next(recording.tests_folder.glob("*.json"))
    raw = json.loads(record.read_text())
    raw["exchanges"][1]["sent_ns"] = 2.5
    record.write_text(json.dumps(raw))
    with pytest.raises(SystemExit, match=r"t1\.json: not a test record: exchange 1: "):
        cli.main(["hooks", "--recording", str(recording.folder)])


def test_the_frame_reader_splits_on_file_newlines_only(tmp_path: Path) -> None:
    """Review round 2, finding 8."""
    path = tmp_path / "frames.jsonl"
    odd = ExecutionInterval(ExecutionPhase.BEFORE_TEST, "A#a\u2028b\u2029c", "pkg.A.t1", "pkg.A", 1, 2)
    path.write_text(json.dumps(odd.to_dict(), ensure_ascii=False) + "\n", encoding="utf-8")
    assert ExecutionIntervalFile(path).read() == [odd]
