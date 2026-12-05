import base64
import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.hooks.frames import Frame, FrameFile, FrameKind
from lesstests.hooks.imports import JavaAgentRun, PytestPluginRun
from lesstests.record.recording import Recording
from lesstests.subject.java import JavaTest, Outcome

JAVA_EVENTS = """\
100\tagent\tstart\t-\t-\tmain\tpolicy=-
110\tclass\tstart\t-\tpkg.ATest\tmain\t
120\tbeforeAll\tstart\tpkg.Base#setupAll\t-\tmain\t
130\tbeforeAll\tend\tpkg.Base#setupAll\t-\tmain\t
140\ttest\tstart\t-\tpkg.ATest#one\tmain\t
150\tconstruct\tstart\tpkg.ATest#<init>\t-\tmain\t
160\tconstruct\tend\tpkg.ATest#<init>\t-\tmain\t
170\tbeforeEach\tstart\tpkg.Ext#beforeEach\tpkg.ATest#one\tmain\t
180\tbeforeEach\tend\tpkg.Ext#beforeEach\tpkg.ATest#one\tmain\t
190\tbody\tstart\tpkg.ATest#one\tpkg.ATest#one\tmain\t
200\tbody\tend\tpkg.ATest#one\tpkg.ATest#one\tmain\t
210\ttest\tend\t-\tpkg.ATest#one\tmain\tFAILED
220\ttest\tstart\t-\tpkg.ATest#two\tmain\t
230\tbody\tstart\tpkg.ATest#two\tpkg.ATest#two\tmain\t
240\tbody\tend\tpkg.ATest#two\tpkg.ATest#two\tmain\t
250\ttest\tend\t-\tpkg.ATest#two\tmain\tSUCCESSFUL
260\tclass\tend SUCCESSFUL\t-\tpkg.ATest\tmain\t
"""


def _exchange_dict(path: str) -> dict[str, object]:
    return {
        "request": {"method": "GET", "target": path, "headers": [], "body": {"text": ""}},
        "response": {"status": 200, "reason": "", "headers": [], "body": {"text": ""}},
    }


def test_the_java_agent_run_becomes_frames_and_a_recording(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    (run / "hoist-events.tsv").write_text(JAVA_EVENTS)
    rows = [{"ns": 125, "exchange": _exchange_dict("/a")}, {"ns": 126, "error": "reset"}]
    rows += [{"ns": 175, "exchange": _exchange_dict("/b")}, {"ns": 235, "exchange": _exchange_dict("/c")}]
    (run / "proxy.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))

    recording = JavaAgentRun(run).write(tmp_path / "rec")
    frames = FrameFile(tmp_path / "rec" / "frames.jsonl").read()
    assert frames == [
        Frame(FrameKind.SHARED, "pkg.Base#setupAll", "", "pkg.ATest", 120, 130, "main"),
        Frame(FrameKind.SHARED, "pkg.ATest#<init>", "", "pkg.ATest", 150, 160, "main"),
        Frame(FrameKind.BEFORE_TEST, "pkg.Ext#beforeEach", "pkg.ATest.one", "pkg.ATest", 170, 180, "main"),
        Frame(FrameKind.BODY, "", "pkg.ATest.one", "pkg.ATest", 190, 200, "main"),
        Frame(FrameKind.BODY, "", "pkg.ATest.two", "pkg.ATest", 230, 240, "main"),
    ]

    # The request before the first test lands in the first test's record, and the error row is left out.
    records = {record.test.id: record for record in recording.records()}
    assert [exchange.request.target for exchange in records["pkg.ATest.one"].exchanges] == ["/a", "/b"]
    assert [exchange.sent_ns for exchange in records["pkg.ATest.two"].exchanges] == [235]
    assert records["pkg.ATest.one"].outcome is Outcome.FAILED
    assert records["pkg.ATest.two"].outcome is Outcome.PASSED


def _event(ns: int, event: str, test: str, **fields: object) -> str:
    return json.dumps({"ns": ns, "event": event, "test": test, **fields}) + "\n"


def test_the_pytest_plugin_run_becomes_frames_and_a_recording(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    node = "src/tests/test_a.py::test_one[0.5]"
    module = {"phase": "setup", "key": "conftest.py:3:collection", "scope": "module"}
    function = {"key": "test_a.py:7:setup", "scope": "function"}
    events = [
        _event(1, "collection", "", order=[node]),
        _event(10, "start", node, **module),
        _event(20, "end", node, **module),
        _event(30, "start", node, phase="setup", **function),
        _event(40, "end", node, phase="setup", **function),
        _event(50, "start", node, phase="body"),
        _event(60, "end", node, phase="body"),
        _event(61, "result", node, when="call", outcome="failed"),
        _event(70, "start", node, phase="teardown", **function),
        _event(80, "end", node, phase="teardown", **function),
        _event(81, "result", node, when="teardown", outcome="passed"),
    ]
    (run / "events.jsonl").write_text("".join(events))
    exchange = {"arrival_ns": 35, "method": "PUT", "target": "/collections/a", "request_headers": [["A", "b"]]}
    exchange |= {"request_body_b64": base64.b64encode(b"{}").decode(), "status": 200, "response_headers": []}
    (run / "exchanges.jsonl").write_text(json.dumps(exchange) + "\n")

    recording = PytestPluginRun(run).write(tmp_path / "rec")
    test = "src.tests.test_a.test_one[0%2E5]"
    assert [(frame.kind, frame.test, frame.group) for frame in FrameFile(tmp_path / "rec" / "frames.jsonl").read()] == [
        (FrameKind.SHARED, "", "src.tests.test_a"),
        (FrameKind.BEFORE_TEST, test, "src.tests.test_a"),
        (FrameKind.BODY, test, "src.tests.test_a"),
        (FrameKind.AFTER_TEST, test, "src.tests.test_a"),
    ]
    [record] = recording.records()
    assert record.test.id == test
    assert record.outcome is Outcome.FAILED
    assert record.exchanges[0].request.body.data == b"{}"
    assert record.exchanges[0].sent_ns == 35


def test_a_class_inside_a_pytest_node_joins_the_test_id() -> None:
    assert PytestPluginRun.test_id("tests/test_b.py::TestApi::test_get[a/b]") == "tests.test_b::TestApi.test_get[a%2Fb]"


def test_hooks_import_refuses_an_existing_folder_and_a_run_without_tests(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    (run / "events.jsonl").write_text(_event(1, "collection", "", order=[]))
    (run / "exchanges.jsonl").write_text("")
    with pytest.raises(SystemExit, match="exists already"):
        cli.main(["hooks-import", "--helper", "pytest-plugin", "--run", str(run), "--out", str(run)])
    with pytest.raises(SystemExit, match="holds no test"):
        cli.main(["hooks-import", "--helper", "pytest-plugin", "--run", str(run), "--out", str(tmp_path / "rec")])
    assert not Recording(tmp_path / "rec").tests_folder.exists()


def _java_run(tmp_path: Path, events: list[str], proxy: list[tuple[int, str]], cut: bool = False) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    started = [event.split()[4] for event in events if event.split()[1:3] == ["class", "start"]]
    ended = {event.split()[4] for event in events if event.split()[1:3] == ["class", "end"]}
    events = events + ([] if cut else [f"999 class end - {name} main" for name in started[::-1] if name not in ended])
    (run / "hoist-events.tsv").write_text("".join("\t".join(event.split()) + "\t\n" for event in events))
    rows = [{"ns": ns, "exchange": _exchange_dict(path)} for ns, path in proxy]
    (run / "proxy.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return run


def _targets(recording: Recording) -> dict[str, list[str]]:
    return {record.test.id: [item.request.target for item in record.exchanges] for record in recording.records()}


def test_distinct_pytest_cases_keep_distinct_ids_that_turn_back() -> None:
    """Review point 2."""
    nodes = ["t/test_a.py::test_path[a/b]", "t/test_a.py::test_path[a_b]", "t/test_a.py::T::test_x[0.5%]"]
    ids = [PytestPluginRun.test_id(node) for node in nodes]
    assert len(set(ids)) == 3
    assert [PytestPluginRun.node_id(test) for test in ids] == nodes


def test_the_java_import_gives_requests_to_the_test_that_started_last(tmp_path: Path) -> None:
    """Review point 3: B starts at 20 but its first frame at 25, and A runs again after B."""
    events = ["5 class start - p.T main", "10 test start - p.T#a main", "12 body start p.T#a p.T#a main"]
    events += ["14 body end p.T#a p.T#a main", "15 test end - p.T#a main SUCCESSFUL", "20 test start - p.T#b main"]
    events += ["25 body start p.T#b p.T#b main", "30 body end p.T#b p.T#b main", "31 test end - p.T#b main SUCCESSFUL"]
    events += ["40 test start - p.T#a main", "41 body start p.T#a p.T#a main", "45 body end p.T#a p.T#a main"]
    events += ["46 test end - p.T#a main SUCCESSFUL"]
    run = _java_run(tmp_path, events, [(13, "/a"), (22, "/b"), (42, "/again")])
    assert _targets(JavaAgentRun(run).write(tmp_path / "rec")) == {"p.T.a": ["/a", "/again"], "p.T.b": ["/b"]}


def test_the_java_import_keeps_owner_and_group_from_when_the_frame_opens(tmp_path: Path) -> None:
    """Review point 4: a nested class and two threads."""
    events = ["1 class start - p.Outer main", "2 class start - p.Outer$Inner main"]
    events += ["3 test start - p.Outer#a t1", "4 beforeEach start p.Ext#beforeEach p.Outer#a t1"]
    events += ["5 beforeEach end p.Ext#beforeEach p.Outer#a t1", "6 test end - p.Outer#a t1 SUCCESSFUL"]
    events += ["7 test start - p.Outer$Inner#b t2", "8 body start p.Outer$Inner#b p.Outer$Inner#b t2"]
    events += ["9 body end p.Outer$Inner#b p.Outer$Inner#b t2", "10 test end - p.Outer$Inner#b t2 SUCCESSFUL"]
    events += ["11 class end - p.Outer$Inner main", "12 afterAll start p.Outer#done - main"]
    events += ["13 afterAll end p.Outer#done - main", "14 class end - p.Outer main"]
    JavaAgentRun(_java_run(tmp_path, events, [])).write(tmp_path / "rec")
    frames = FrameFile(tmp_path / "rec" / "frames.jsonl").read()
    assert [(frame.hook, frame.test, frame.group) for frame in frames] == [
        ("p.Ext#beforeEach", "p.Outer.a", "p.Outer"),
        ("", "p.Outer$Inner.b", "p.Outer$Inner"),
        ("p.Outer#done", "", "p.Outer"),
    ]


def test_the_java_import_keeps_the_worst_outcome_and_reads_aborted_as_skipped(tmp_path: Path) -> None:
    """Review point 5."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3 body start p.T#a p.T#a main"]
    events += ["3 body end p.T#a p.T#a main", "3 test end - p.T#a main FAILED"]
    events += ["4 test start - p.T#a main", "5 test end - p.T#a main SUCCESSFUL"]
    events += ["6 test start - p.T#b main", "7 test end - p.T#b main ABORTED"]
    records = JavaAgentRun(_java_run(tmp_path, events, [])).write(tmp_path / "rec").records()
    assert {record.test.id: record.outcome for record in records} == {"p.T.a": Outcome.FAILED, "p.T.b": Outcome.SKIPPED}


def test_the_pytest_import_keeps_skipped_setups_and_the_worst_outcome(tmp_path: Path) -> None:
    """Review point 5."""
    run = tmp_path / "run"
    run.mkdir()
    skipped, failed = "t/test_a.py::test_skip", "t/test_a.py::test_fail"
    events = [_event(1, "result", skipped, when="setup", outcome="skipped")]
    events += [_event(1, "result", skipped, when="teardown", outcome="passed")]
    events += [_event(2, "start", failed, phase="body"), _event(3, "end", failed, phase="body")]
    events += [_event(4, "result", failed, when="call", outcome="failed")]
    events += [_event(5, "result", failed, when="teardown", outcome="skipped")]
    (run / "events.jsonl").write_text("".join(events))
    (run / "exchanges.jsonl").write_text("")
    records = PytestPluginRun(run).write(tmp_path / "rec").records()
    assert {record.test.method: record.outcome for record in records} == {
        "test_skip": Outcome.SKIPPED,
        "test_fail": Outcome.FAILED,
    }


def test_the_pytest_import_leaves_out_suppressed_setups_and_rows_without_an_answer(tmp_path: Path) -> None:
    """Review points 6 and 7."""
    run = tmp_path / "run"
    run.mkdir()
    node = "t/test_a.py::test_one"
    fixture = {"phase": "setup", "key": "test_a.py:7:setup", "scope": "function", "suppressed": True}
    events = [_event(1, "start", node, **fixture), _event(2, "end", node, **fixture)]
    events += [_event(3, "start", node, phase="body"), _event(9, "end", node, phase="body")]
    events += [_event(10, "result", node, when="teardown", outcome="passed")]
    (run / "events.jsonl").write_text("".join(events))
    answered = {"arrival_ns": 4, "method": "GET", "target": "/a", "request_headers": [], "request_body_b64": ""}
    answered |= {"status": 200, "response_headers": []}
    lost = {"arrival_ns": 5, "method": "GET", "target": "/b", "request_headers": [], "request_body_b64": ""}
    (run / "exchanges.jsonl").write_text(json.dumps(answered) + "\n" + json.dumps(lost | {"error": "reset"}) + "\n")
    recording = PytestPluginRun(run).write(tmp_path / "rec")
    assert [frame.kind for frame in FrameFile(tmp_path / "rec" / "frames.jsonl").read()] == [FrameKind.BODY]
    assert _targets(recording) == {"t.test_a.test_one": ["/a"]}


@pytest.mark.parametrize(
    ("events", "message"),
    [
        (["1 test start - p.T#a main", "15 body start p.T#a p.T#a main", "14 body end p.T#a p.T#a main"], "ends"),
        (["1 test start - p.T#a main", "2 body start p.T#a p.T#a main"], "never ended"),
    ],
)
def test_the_java_import_refuses_a_trace_it_cannot_use(tmp_path: Path, events: list[str], message: str) -> None:
    """Review point 10."""
    run = _java_run(tmp_path, ["0 class start - p.T main", *events], [(3, "/a")])
    with pytest.raises(SystemExit, match=message):
        cli.main(["hooks-import", "--helper", "java-agent", "--run", str(run), "--out", str(tmp_path / "rec")])
    assert not (tmp_path / "rec").exists()


def test_hooks_import_names_a_missing_run(tmp_path: Path) -> None:
    """Review point 12."""
    with pytest.raises(SystemExit, match="hoist-events.tsv"):
        cli.main(["hooks-import", "--helper", "java-agent", "--run", str(tmp_path), "--out", str(tmp_path / "rec")])


def test_the_java_import_reads_skip_rows_as_no_frame(tmp_path: Path) -> None:
    """Review round 2, finding 2. The `agent`, `plan` and `shuffle` rows are those of the real agent."""
    events = ["0 agent start - - main policy=-", "0 plan p.T - - main a", "0 shuffle done p.T - main seed=1"]
    events += ["1 class start - p.T main", "2 test start - p.T#a main"]
    events += ["3 beforeEach skip p.Ext#beforeEach p.T#a main", "4 body start p.T#a p.T#a main"]
    events += ["5 body end p.T#a p.T#a main", "6 afterEach skip p.Ext#afterEach p.T#a main"]
    events += ["7 test end - p.T#a main SUCCESSFUL", "8 class end - p.T main SUCCESSFUL"]
    JavaAgentRun(_java_run(tmp_path, events, [(4, "/a")])).write(tmp_path / "rec")
    assert [frame.kind for frame in FrameFile(tmp_path / "rec" / "frames.jsonl").read()] == [FrameKind.BODY]


@pytest.mark.parametrize(
    ("events", "message"),
    [
        (["2 test start - p.T#a main"], "never finished"),
        (["2 body start p.T#a p.T#a main", "3 body start p.T#a p.T#a main"], "starts again"),
        (["2 beforeEach start p.E#b p.T#a main", "3 beforeEach end p.E#b p.T#b main"], "can't tell"),
    ],
)
def test_the_java_import_refuses_cut_and_unclear_traces(tmp_path: Path, events: list[str], message: str) -> None:
    """Review round 2, findings 3 and 5."""
    run = _java_run(tmp_path, ["1 class start - p.T main", *events], [])
    with pytest.raises(SystemExit, match=message):
        cli.main(["hooks-import", "--helper", "java-agent", "--run", str(run), "--out", str(tmp_path / "rec")])
    assert not (tmp_path / "rec").exists()


def test_a_class_that_ends_on_another_thread_leaves_the_stack(tmp_path: Path) -> None:
    """Review round 2, finding 5."""
    events = ["1 class start - p.Outer t1", "2 class start - p.Outer$Inner t1", "3 class end - p.Outer$Inner t2"]
    events += ["4 afterAll start p.Outer#done - t1", "5 afterAll end p.Outer#done - t1", "6 test start - p.Outer#a t1"]
    events += ["7 body start p.Outer#a p.Outer#a t1", "7 body end p.Outer#a p.Outer#a t1"]
    events += ["7 test end - p.Outer#a t1 SUCCESSFUL"]
    JavaAgentRun(_java_run(tmp_path, events, [])).write(tmp_path / "rec")
    assert {frame.group for frame in FrameFile(tmp_path / "rec" / "frames.jsonl").read()} == {"p.Outer"}


def _pytest_run(tmp_path: Path, events: list[str], rows: list[dict[str, object]]) -> Path:
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    (run / "events.jsonl").write_text("".join(events))
    (run / "exchanges.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return run


def _finished(ns: int, node: str) -> list[str]:
    return [_event(ns, "start", node, phase="body"), _event(ns + 1, "end", node, phase="body")] + [
        _event(ns + 2, "result", node, when=when, outcome="passed") for when in ("setup", "call", "teardown")
    ]


def test_the_pytest_import_refuses_a_run_that_was_cut_off(tmp_path: Path) -> None:
    """Review round 2, finding 3."""
    first, second = "t/test_a.py::test_one", "t/test_a.py::test_two"
    events = [_event(1, "collection", "", order=[first, second]), *_finished(2, first)]
    run = _pytest_run(tmp_path, events, [])
    with pytest.raises(SystemExit, match="1 of 2 collected tests never ran"):
        cli.main(["hooks-import", "--helper", "pytest-plugin", "--run", str(run), "--out", str(tmp_path / "rec")])
    _pytest_run(tmp_path, [*events, *_finished(10, second)], [])
    cli.main(["hooks-import", "--helper", "pytest-plugin", "--run", str(run), "--out", str(tmp_path / "rec")])


@pytest.mark.parametrize(
    ("node", "group"),
    [
        ("test_::name.py::test_case", "test_%3A%3Aname"),
        ("test_colon:.py::TestAPI::test_something", "test_colon%3A::TestAPI"),
        ("t/test_a.py::test_path[a::b]", "t.test_a"),
        ("t/test_a.py::T::test_x[0.5%/]", "t.test_a::T"),
    ],
)
def test_pytest_node_ids_turn_back_and_keep_their_group(node: str, group: str) -> None:
    """Review round 2, finding 4."""
    test = PytestPluginRun.test_id(node)
    assert PytestPluginRun.node_id(test) == node
    assert JavaTest.from_id(test).class_name == group


@pytest.mark.parametrize("bad", [None, 2.5, "7"])
def test_the_pytest_import_checks_every_time_before_it_writes(tmp_path: Path, bad: object) -> None:
    """Review round 2, finding 6."""
    node = "t/test_a.py::test_one"
    row = {"arrival_ns": bad, "method": "GET", "target": "/a", "request_headers": [], "request_body_b64": ""}
    run = _pytest_run(tmp_path, _finished(2, node), [row | {"status": 200, "response_headers": []}])
    with pytest.raises(SystemExit, match="arrival_ns"):
        cli.main(["hooks-import", "--helper", "pytest-plugin", "--run", str(run), "--out", str(tmp_path / "rec")])
    _pytest_run(tmp_path, [_event(bad, "start", node, phase="body")], [])  # type: ignore[arg-type]
    with pytest.raises(SystemExit, match="ns"):
        cli.main(["hooks-import", "--helper", "pytest-plugin", "--run", str(run), "--out", str(tmp_path / "rec")])
    assert not (tmp_path / "rec").exists()


def _import(run: Path, out: Path, helper: str = "pytest-plugin", *more: str) -> None:
    cli.main(["hooks-import", "--helper", helper, "--run", str(run), "--out", str(out), *more])


def test_a_pytest_node_that_runs_twice_must_finish_twice(tmp_path: Path) -> None:
    """Review round 3, point 1."""
    node = "t/test_a.py::test_one"
    cut = [*_finished(2, node), _event(10, "start", node, phase="body"), _event(11, "end", node, phase="body")]
    run = _pytest_run(tmp_path, [_event(1, "collection", "", order=[node, node]), *cut], [])
    with pytest.raises(SystemExit, match="never finished"):
        _import(run, tmp_path / "rec")


def test_a_junit_factory_cut_after_its_first_child_is_refused(tmp_path: Path) -> None:
    """Review round 3, point 1: the factory and its children share one test id."""
    events = ["1 class start - p.T main", "2 test start - p.T#make main", "3 test start - p.T#make main"]
    events += ["4 test end - p.T#make main SUCCESSFUL"]
    with pytest.raises(SystemExit, match="never finished"):
        _import(_java_run(tmp_path, events, []), tmp_path / "rec", "java-agent")


def test_a_pytest_run_that_stopped_early_needs_a_flag(tmp_path: Path) -> None:
    """Review round 3, point 2: `pytest -x` stops after a failure and runs no more tests."""
    first, second = "t/test_a.py::test_one", "t/test_a.py::test_two"
    failed = _finished(2, first)
    failed[3] = _event(4, "result", first, when="call", outcome="failed")
    run = _pytest_run(tmp_path, [_event(1, "collection", "", order=[first, second]), *failed], [])
    with pytest.raises(SystemExit, match="1 of 2 collected tests never ran.*--stopped-early"):
        _import(run, tmp_path / "rec")
    _import(run, tmp_path / "rec", "pytest-plugin", "--stopped-early")
    assert [record.test.method for record in Recording(tmp_path / "rec").records()] == ["test_one"]


def test_a_java_test_end_time_must_be_a_whole_number(tmp_path: Path) -> None:
    """Review round 3, point 3."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3.5 test end - p.T#a main SUCCESSFUL"]
    with pytest.raises(SystemExit, match=r"hoist-events.tsv:3: ns is not a whole number"):
        _import(_java_run(tmp_path, events, []), tmp_path / "rec", "java-agent")


@pytest.mark.parametrize(
    ("node", "group"),
    [
        ("split.py::dir/test_x.py::test_a", "split%2Epy%3A%3Adir.test_x"),
        ("t/test_a.py::Test[brackets]::test_x[1]", "t.test_a::Test[brackets]"),
    ],
)
def test_pytest_paths_and_classes_keep_their_group(node: str, group: str) -> None:
    """Review round 3, point 4."""
    test = PytestPluginRun.test_id(node)
    assert PytestPluginRun.node_id(test) == node
    assert JavaTest.from_id(test).class_name == group


def test_a_long_id_gets_a_safe_file_name_and_a_failed_import_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3, point 5."""
    node = "t/test_a.py::test_one[" + ":" * 90 + "]"
    run = _pytest_run(tmp_path, _finished(2, node), [])
    _import(run, tmp_path / "rec")
    [record] = Recording(tmp_path / "rec").records()
    assert len(record.test.id.encode()) <= 200
    assert record.test.class_name == "t.test_a"

    def broken(self: FrameFile, frames: list[Frame]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(FrameFile, "write", broken)
    with pytest.raises(SystemExit, match="disk full"):
        _import(run, tmp_path / "other")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["rec", "run"]


@pytest.mark.parametrize(("helper", "name"), [("java-agent", "hoist-events.tsv"), ("pytest-plugin", "events.jsonl")])
def test_a_run_without_events_says_so(tmp_path: Path, helper: str, name: str) -> None:
    """Review round 3, point 6."""
    run = tmp_path / "run"
    run.mkdir()
    (run / "proxy.jsonl").write_text("")
    (run / "exchanges.jsonl").write_text("")
    with pytest.raises(SystemExit, match=f"run has no {name}"):
        _import(run, tmp_path / "rec", helper)
    (run / name).write_text("")
    with pytest.raises(SystemExit, match="holds no test"):
        _import(run, tmp_path / "rec", helper)


def test_a_parameterized_container_ends_without_a_test_id(tmp_path: Path) -> None:
    """The agent ends the container of a parameterized method with `-`, as in the saved Fineract traces."""
    events = ["1 class start - p.T main", "2 test start - p.T#each main", "3 test start - p.T#each main"]
    events += ["3 body start p.T#each p.T#each main", "3 body end p.T#each p.T#each main"]
    events += ["4 test end - p.T#each main SUCCESSFUL", "5 test start - p.T#each main"]
    events += ["6 test end - p.T#each main FAILED", "7 test end - - main SUCCESSFUL"]
    records = JavaAgentRun(_java_run(tmp_path, events, [])).write(tmp_path / "rec").records()
    assert [(record.test.id, record.outcome) for record in records] == [("p.T.each", Outcome.FAILED)]


@pytest.mark.parametrize(
    ("event", "message"),
    [
        (_event(5, "leftover_threads", "", names=["t"]), "leftover_threads"),
        (_event(5, "start", "t/test_a.py::test_one", phase="setUp", key="k"), "setUp"),
        (_event(5, "start", "t/test_a.py::test_one", phase="call"), "call"),
        (_event(5, "start", "t/test_a.py::test_one", phase="setup", key="k"), '"phase": "setup"'),
    ],
)
def test_the_pytest_import_refuses_rows_it_does_not_know(tmp_path: Path, event: str, message: str) -> None:
    """Review round 4, point 1: the Vault plugin writes such rows, and they once landed under shared."""
    run = _pytest_run(tmp_path, [event, *_finished(10, "t/test_a.py::test_one")], [])
    with pytest.raises(SystemExit, match=f"does not know.*{message}"):
        _import(run, tmp_path / "rec")


def test_a_suppressed_start_needs_a_suppressed_end(tmp_path: Path) -> None:
    """Review round 4, point 1."""
    node = "t/test_a.py::test_one"
    fixture = {"phase": "setup", "key": "k", "scope": "function"}
    events = [_event(1, "start", node, suppressed=True, **fixture), _event(2, "end", node, **fixture)]
    with pytest.raises(SystemExit, match="a suppressed start with an ordinary end"):
        _import(_pytest_run(tmp_path, [*events, *_finished(3, node)], []), tmp_path / "rec")


@pytest.mark.parametrize(("kind", "phase"), [("callback", "start"), ("body", "begin")])
def test_the_java_import_refuses_rows_it_does_not_know(tmp_path: Path, kind: str, phase: str) -> None:
    """Review round 4, point 1."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", f"3 {kind} {phase} p.T#a p.T#a main"]
    with pytest.raises(SystemExit, match="does not know"):
        _import(_java_run(tmp_path, events, []), tmp_path / "rec", "java-agent")


def test_tests_that_ran_without_a_body_frame_are_refused(tmp_path: Path) -> None:
    """Review round 4, point 2."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3 test end - p.T#a main SUCCESSFUL"]
    with pytest.raises(SystemExit, match="no test body"):
        _import(_java_run(tmp_path, events, [(2, "/a")]), tmp_path / "rec", "java-agent")


def test_body_requests_that_all_fall_under_shared_are_refused(tmp_path: Path) -> None:
    """Review round 4, point 2."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3 body start p.T#a p.T#a main"]
    events += ["4 beforeAll start p.T#lazy - main", "6 beforeAll end p.T#lazy - main", "7 body end p.T#a p.T#a main"]
    events += ["8 test end - p.T#a main SUCCESSFUL"]
    with pytest.raises(SystemExit, match="under shared"):
        _import(_java_run(tmp_path, events, [(5, "/a")]), tmp_path / "rec", "java-agent")


def test_a_frame_without_its_hook_or_test_is_refused(tmp_path: Path) -> None:
    """Review round 4, point 2: a frame with no name is a sign of a helper the import misreads."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3 body start p.T#a p.T#a main"]
    events += ["4 body end p.T#a p.T#a main", "5 beforeAll start - - main", "6 beforeAll end - - main"]
    events += ["7 test end - p.T#a main SUCCESSFUL"]
    with pytest.raises(SystemExit, match="no name"):
        _import(_java_run(tmp_path, events, []), tmp_path / "rec", "java-agent")


@pytest.mark.parametrize(
    ("events", "message"),
    [
        (["2 test start - p.T#a t1", "3 test start - p.T#b t2", "4 test end - p.T#b t2 FAILED"], "overlap"),
        (["2 test start - p.T#a main", "3 test end - - main SUCCESSFUL"], "no open container"),
        (["2 test start - p.T#a t1", "3 test start - p.T#a t1", "4 test end - p.T#a t1 SUCCESSFUL"], "container"),
    ],
)
def test_the_java_import_refuses_ends_it_cannot_pair(tmp_path: Path, events: list[str], message: str) -> None:
    """Review round 4, point 3."""
    events = ["1 class start - p.T main", *events, "8 test end - - t2 SUCCESSFUL"]
    with pytest.raises(SystemExit, match=message):
        _import(_java_run(tmp_path, events, []), tmp_path / "rec", "java-agent")


def test_a_class_that_never_ended_is_refused(tmp_path: Path) -> None:
    """Review round 4, point 3: the JVM halted in `@AfterAll`."""
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3 body start p.T#a p.T#a main"]
    events += ["4 body end p.T#a p.T#a main", "5 test end - p.T#a main SUCCESSFUL"]
    with pytest.raises(SystemExit, match="never ended"):
        _import(_java_run(tmp_path, events, [], cut=True), tmp_path / "rec", "java-agent")


def _small_java_run(tmp_path: Path) -> Path:
    events = ["1 class start - p.T main", "2 test start - p.T#a main", "3 body start p.T#a p.T#a main"]
    return _java_run(tmp_path, [*events, "4 body end p.T#a p.T#a main", "5 test end - p.T#a main SUCCESSFUL"], [])


def test_publishing_never_replaces_a_folder_made_during_the_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 4, point 4."""
    run, out = _small_java_run(tmp_path), tmp_path / "rec"
    write = FrameFile.write

    def late(self: FrameFile, frames: list[Frame]) -> None:
        write(self, frames)
        out.mkdir()

    monkeypatch.setattr(FrameFile, "write", late)
    with pytest.raises(SystemExit):
        _import(run, out, "java-agent")
    assert list(out.iterdir()) == []
    assert sorted(path.name for path in tmp_path.iterdir()) == ["rec", "run"]


def test_a_stale_staging_folder_goes_away(tmp_path: Path) -> None:
    """Review round 4, point 4: an earlier import was killed before it published."""
    run = _small_java_run(tmp_path)
    (tmp_path / ".rec.importing" / "tests").mkdir(parents=True)
    _import(run, tmp_path / "rec", "java-agent")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["rec", "run"]


def test_long_ids_match_between_frames_and_records_and_long_paths_fit(tmp_path: Path) -> None:
    """Review round 4, point 5 (finding 4)."""
    node = "/".join(["d" * 40] * 8) + "/test_a.py::test_one[" + "x" * 150 + "]"
    run = _pytest_run(tmp_path, _finished(2, node), [])
    _import(run, tmp_path / "rec")
    [record] = Recording(tmp_path / "rec").records()
    assert len(record.test.id.encode()) <= 200
    assert {frame.test for frame in FrameFile(tmp_path / "rec" / "frames.jsonl").read()} == {record.test.id}


def test_faults_on_an_imported_recording_says_why_it_stops(tmp_path: Path) -> None:
    """Review round 4, point 5 (finding 4)."""
    _import(_small_java_run(tmp_path), tmp_path / "rec", "java-agent")
    with pytest.raises(SystemExit, match="no API description"):
        cli.main(["faults", "--recording", str(tmp_path / "rec"), "--out", str(tmp_path / "f.json")])


def test_a_parameter_with_colons_and_brackets_keeps_the_group() -> None:
    """Review round 4, point 5 (finding 5)."""
    node = "t/test_a.py::test_x[a::b[c]]"
    test = PytestPluginRun.test_id(node)
    assert (JavaTest.from_id(test).class_name, PytestPluginRun.node_id(test)) == ("t.test_a", node)


def test_stopped_early_needs_a_failed_test(tmp_path: Path) -> None:
    """Review round 4, point 5 (finding 5): a kill in setup leaves no event and no failure."""
    first, second = "t/test_a.py::test_one", "t/test_a.py::test_two"
    run = _pytest_run(tmp_path, [_event(1, "collection", "", order=[first, second]), *_finished(2, first)], [])
    with pytest.raises(SystemExit, match="no test failed"):
        _import(run, tmp_path / "rec", "pytest-plugin", "--stopped-early")
