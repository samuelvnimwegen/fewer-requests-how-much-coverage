import argparse
import base64
import http.client
import json
import os
import shlex
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from request_owners import RequestOwners

from lesstests import cli
from lesstests.record import proxy
from lesstests.record.proxy import Address
from lesstests.select.selection import CoverBudget
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker
from lesstests.suite.watch import Mark, SuiteJoin, Watch

SUITE = """
import pytest

@pytest.fixture
def broken():
    raise RuntimeError("no setup")

def test_passes(): pass
def test_fails(): assert False
def test_errors_in_setup(broken): pass
@pytest.mark.skip
def test_skipped(): pass
@pytest.mark.parametrize("value", [1, 2])
def test_many(value): pass
"""


class _Api(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = b'{"id": 7}'
        self.send_response(201)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "session=secret")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def api() -> Iterator[Address]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Api)
    Thread(target=server.serve_forever, daemon=True).start()
    yield Address("127.0.0.1", server.server_address[1])
    server.shutdown()
    server.server_close()


def _exchange(ns: int, target: str = "/pets") -> str:
    row = {"ns": ns, "method": "GET", "target": target, "status": 200, "request_body": "", "answer_body": ""}
    return json.dumps(row) + "\n"


def _marks(path: Path, *marks: Mark) -> None:
    rows = [{"test": m.test, "start_ns": m.start_ns, "end_ns": m.end_ns, "outcome": m.outcome} for m in marks]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_a_watch_writes_every_exchange_with_its_time_and_no_header(api: Address, tmp_path: Path) -> None:
    """Requirement: The file holds the request, the answer and a time, and never a header value."""
    with Watch(Address("127.0.0.1", 0), api, tmp_path / "run") as watch:
        request = urllib.request.Request(f"http://127.0.0.1:{watch.port}/pets?dry=1", data=b'{"name": "rex"}')
        request.add_header("Authorization", "Bearer secret")
        with urllib.request.urlopen(request) as answer:
            assert answer.status == 201
    text = (tmp_path / "run" / "exchanges.jsonl").read_text()
    (row,) = [json.loads(line) for line in text.splitlines()]
    assert (row["method"], row["target"], row["status"]) == ("POST", "/pets?dry=1", 201)
    assert base64.b64decode(row["request_body"]) == b'{"name": "rex"}'
    assert base64.b64decode(row["answer_body"]) == b'{"id": 7}'
    assert row["ns"] > 0
    assert "secret" not in text


def test_plain_connect_refuses_tls_and_the_next_tunnel_joins_normally(api: Address, tmp_path: Path) -> None:
    with Watch(Address("127.0.0.1", 0), api, tmp_path) as watch:
        tls = http.client.HTTPSConnection("127.0.0.1", watch.port, timeout=3)
        tls.set_tunnel("localhost", api.port)
        try:
            with pytest.raises(ssl.SSLError, match="ACCESS_DENIED"):
                tls.request("GET", "/secret")
        finally:
            tls.close()
        client = http.client.HTTPConnection("127.0.0.1", watch.port, timeout=3)
        client.set_tunnel("localhost", api.port)
        try:
            client.request("POST", "/pets", body=b"{}")
            assert client.getresponse().read() == b'{"id": 7}'
        finally:
            client.close()
    exchanges = tmp_path / "exchanges.jsonl"
    error, answer = map(json.loads, exchanges.read_text().splitlines())
    assert "plain HTTP" in error["error"] and "TLS" in error["error"]
    join = SuiteJoin([Mark("pets", 0, answer["ns"] + 1, "passed")])
    recording = join.recording(exchanges)
    assert [(call.test, call.target) for call in recording.calls] == [("pets", "/pets")]
    assert SuitePicker(recording).automatic == {"pets"}
    assert SuitePicker(recording).pick(CoverBudget()).tests == ["pets"]
    assert join.unanswered == 1


def test_a_request_the_api_never_answered_is_written_and_counted(tmp_path: Path, refused_port: int) -> None:
    """Requirement: Join counts an unanswered request and retains its sent fields."""
    dead = Address("127.0.0.1", refused_port)
    with Watch(Address("127.0.0.1", 0), dead, tmp_path) as watch, pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(f"http://127.0.0.1:{watch.port}/pets?q=2", data=b'{"value":7}')
    assert error.value.code == 502
    (row,) = [json.loads(line) for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    assert "error" in row
    assert 0 < row["sent_ns"] <= row["ns"]
    join = SuiteJoin([Mark("t::a", 0, row["ns"] + 1, "passed")])
    recording = join.recording(tmp_path / "exchanges.jsonl")
    assert (recording.unowned, join.unanswered) == (0, 1)
    assert recording.calls == [Call("t::a", "POST", "/pets?q=2", None, b'{"value":7}')]


def test_an_exchange_that_comes_back_after_the_stop_is_dropped_quietly(api: Address, tmp_path: Path) -> None:
    """Requirement: A request in flight at the stop can not crash its thread on the closed file."""
    watch = Watch(Address("127.0.0.1", 0), api, tmp_path)
    with watch:
        pass
    watch._log.fail("late")  # noqa: SLF001
    assert (tmp_path / "exchanges.jsonl").read_text() == ""


def test_a_watch_names_the_plugin_and_the_marks_file(api: Address, tmp_path: Path) -> None:
    """Requirement: The printed pytest arguments point into the run folder, and the plugin folder holds the plugin."""
    watch = Watch(Address("127.0.0.1", 0), api, tmp_path)
    marks = shlex.quote(str(tmp_path / "marks.jsonl"))
    assert watch.pytest_arguments == f"-p lesstests_marks --lesstests-marks {marks}"
    assert (Watch.plugin_folder() / "lesstests_marks.py").is_file()


def test_a_request_belongs_to_the_test_running_at_its_time(tmp_path: Path) -> None:
    """Requirement: The edges of a test count, and a time between two tests or outside the run has no owner."""
    join = SuiteJoin([Mark("b", 30, 40, "passed"), Mark("a", 10, 20, "passed")])
    owners = RequestOwners.at(join, tmp_path, 9, 10, 15, 20, 25, 30, 40, 41)
    assert owners == [None, "a", "a", "a", None, "b", "b", None]


def test_the_join_writes_the_layout_in_run_order(tmp_path: Path) -> None:
    """Requirement: Tests come in start order with their outcomes, and unowned requests are only counted."""
    _marks(tmp_path / "marks.jsonl", Mark("t::b", 30, 40, "failed"), Mark("t::a", 10, 20, "passed"))
    (tmp_path / "exchanges.jsonl").write_text(_exchange(35, "/b") + _exchange(15, "/a") + _exchange(25) + "\n")
    recording = SuiteJoin.read(tmp_path / "marks.jsonl").run_folder(tmp_path)
    assert recording.tests == ["t::a", "t::b"]
    assert recording.outcomes == {"t::a": "passed", "t::b": "failed"}
    assert [(call.test, call.target) for call in recording.calls] == [("t::b", "/b"), ("t::a", "/a")]
    assert recording.unowned == 1
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == recording.calls


@pytest.mark.parametrize("name", ["t::a", "jest#a@1", "vitest#a@1", "mocha#a@1", "playwright#a@1"])
def test_a_test_that_ran_twice_is_listed_once_with_its_last_outcome(
    tmp_path: Path, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the final attempt can put a request in the passing pool."""
    _marks(tmp_path / "marks.jsonl", Mark(name, 10, 20, "failed"), Mark(name, 30, 40, "passed"))
    (tmp_path / "exchanges.jsonl").write_text(_exchange(15, "/failed") + _exchange(25) + _exchange(35, "/passed"))
    join = SuiteJoin.read(tmp_path / "marks.jsonl")
    recording = join.run_folder(tmp_path)
    assert (recording.tests, recording.outcomes) == ([name], {name: "passed"})
    assert [(call.test, call.target) for call in recording.calls] == [(name, "/passed")]
    assert recording.unowned == 2
    assert RequestOwners.at(join, tmp_path, 15, 35) == [None, name]
    cli.main(["join", "--run", str(tmp_path)])
    assert "1 from earlier attempts" in capsys.readouterr().out


def test_the_plugin_writes_one_mark_per_test_with_its_worst_outcome(tmp_path: Path) -> None:
    """Requirement: A real pytest run leaves the ids, ordered times and outcomes, also for a setup error."""
    (tmp_path / "test_made_up.py").write_text(SUITE)
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "lesstests_marks"]
    environment = {**os.environ, "PYTHONPATH": str(Watch.plugin_folder())}
    subprocess.run([*command, "--lesstests-marks", "marks.jsonl"], cwd=tmp_path, env=environment, check=False)
    marks = SuiteJoin.read(tmp_path / "marks.jsonl").marks
    assert {mark.test.split("::")[1]: mark.outcome for mark in marks} == {
        "test_passes": "passed",
        "test_fails": "failed",
        "test_errors_in_setup": "failed",
        "test_skipped": "skipped",
        "test_many[1]": "passed",
        "test_many[2]": "passed",
    }
    assert all(mark.start_ns <= mark.end_ns for mark in marks)
    assert all(before.end_ns <= after.start_ns for before, after in zip(marks, marks[1:], strict=False))


def test_the_plugin_stays_quiet_without_its_option(tmp_path: Path) -> None:
    """Requirement: Loading the plugin alone writes nothing and breaks no run."""
    (tmp_path / "test_made_up.py").write_text("def test_passes(): pass\n")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "lesstests_marks"]
    environment = {**os.environ, "PYTHONPATH": str(Watch.plugin_folder())}
    assert subprocess.run(command, cwd=tmp_path, env=environment, check=False).returncode == 0
    assert sorted(path.name for path in tmp_path.iterdir() if path.suffix == ".jsonl") == []


def test_the_join_command_counts_what_it_wrote(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: `join` writes the layout next to the two files and prints the counts."""
    _marks(tmp_path / "marks.jsonl", Mark("t::a", 10, 20, "passed"), Mark("t::b", 30, 40, "failed"))
    (tmp_path / "exchanges.jsonl").write_text(_exchange(15) + _exchange(50))
    cli.main(["join", "--run", str(tmp_path)])
    expected = "2 tests (1 passed), 1 requests with a test, 1 outside every test, 0 with no answer.\n"
    assert capsys.readouterr().out == expected
    assert (tmp_path / "suite.jsonl").is_file()


@pytest.mark.parametrize(
    ("jvm", "traffic", "hint"),
    [(True, "", True), (False, "", False), (True, _exchange(50), False), (True, '{"ns":15,"error":"refused"}', False)],
)
def test_join_explains_empty_jvm_traffic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], jvm: bool, traffic: str, hint: bool
) -> None:
    """Give port advice only when the Java listener marked tests but no traffic arrived."""
    _marks(tmp_path / "marks.jsonl", Mark("Api#one", 10, 20, "passed"))
    (tmp_path / "exchanges.jsonl").write_text(traffic)
    if jvm:
        (tmp_path / "lesstests.jar").touch()
    cli.main(["join", "--run", str(tmp_path)])
    output = capsys.readouterr()
    assert "0 requests with a test" in output.out
    assert (
        "--listen" in output.err and "--upstream" in output.err and "docs/jvm.md#java-test-server-ports" in output.err
    ) is hint
    assert SuiteRecording.load(tmp_path / "suite.jsonl").tests == ["Api#one"]


def test_the_join_command_stops_without_marks(tmp_path: Path) -> None:
    """Requirement: A run folder the suite never wrote into gives a message, not a trace."""
    with pytest.raises(SystemExit, match="marks plugin"):
        cli.main(["join", "--run", str(tmp_path)])


@pytest.mark.parametrize("listener", ["JUnitMarks", "TestNGMarks"])
def test_join_says_when_a_green_build_never_reached_the_listener(tmp_path: Path, listener: str) -> None:
    """Requirement: A JUnit 4 build passes without the JUnit Platform, so exit code 0 alone is no recording."""
    (tmp_path / "build.status").write_text("0\n")
    with zipfile.ZipFile(tmp_path / "lesstests.jar", "w") as jar:
        jar.writestr(f"lesstests/{listener}.class", b"")
    with pytest.raises(SystemExit, match="The build passed, but the listener saw no test") as stop:
        cli.main(["join", "--run", str(tmp_path)])
    assert ("junit-vintage-engine" in str(stop.value)) == (listener == "JUnitMarks")


def test_watch_parses_bracketed_ipv6() -> None:
    assert cli.WatchCommand.address("[::1]:8080") == Address("::1", 8080)
    assert cli.WatchCommand.address("[0:0:0:0:0:0:0:1]:0") == Address("::1", 0)
    for invalid in ("[invalid]:8080", "::1:8080", "[::1]:65536"):
        with pytest.raises(argparse.ArgumentTypeError):
            cli.WatchCommand.address(invalid)


def test_an_address_is_a_port_or_a_host_and_port() -> None:
    """Requirement: A bare port means this machine, and anything else without a port is refused."""
    assert cli.WatchCommand.address("8081") == Address("127.0.0.1", 8081)
    assert cli.WatchCommand.address("api.local:80") == Address("api.local", 80)
    with pytest.raises(argparse.ArgumentTypeError):
        cli.WatchCommand.address("api.local")


def test_streaming_join_matches_the_saved_recording(tmp_path: Path) -> None:
    marks = [Mark("a", 0, 5, "failed"), Mark("b", 6, 8, "passed"), Mark("a", 10, 12, "passed")]
    join = SuiteJoin(marks)
    exchanges = tmp_path / "exchanges.jsonl"
    exchanges.write_text(_exchange(12) + '\n{"ns":7,"error":"broken"}\n' + _exchange(0) + _exchange(9))
    expected = join.run_folder(tmp_path)
    layout = tmp_path / "suite.jsonl"
    content = layout.read_bytes()
    layout.unlink()
    head, count = join.write(tmp_path)
    assert layout.read_bytes() == content
    assert head.head == expected.head
    assert json.loads((tmp_path / "suite.jsonl").read_text().splitlines()[0])["request_count"] == count
    assert (count, head.calls, head.unowned, join.unanswered, join.retried) == (1, [], 2, 1, 1)
    assert SuiteRecording.load(layout).unanswered == 1
    assert (join.with_requests, join.incomplete) == ({"a", "b"}, 0)
    exchanges.write_text(json.dumps({**json.loads(_exchange(7)), "incomplete": True}))
    join.write(tmp_path)
    assert (join.with_requests, join.incomplete) == ({"b"}, 1)


def test_join_refuses_overlapping_windows_before_writing(tmp_path: Path) -> None:
    _marks(tmp_path / "marks.jsonl", Mark("b", 15, 25, "passed"), Mark("a", 10, 20, "passed"))
    (tmp_path / "exchanges.jsonl").write_text(_exchange(17))
    with pytest.raises(ValueError, match="overlap.*serial"):
        SuiteJoin.read(tmp_path / "marks.jsonl").write(tmp_path)
    assert not (tmp_path / "suite.jsonl").exists()


def test_join_refuses_ambiguous_test_times() -> None:
    with pytest.raises(ValueError, match="overlap"):
        SuiteJoin([Mark("a", 10, 30, "passed"), Mark("b", 20, 40, "passed")])
    with pytest.raises(ValueError, match="before"):
        SuiteJoin([Mark("a", 30, 10, "passed")])


def test_xdist_cannot_overwrite_the_marks_file(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("def test_ok(): pass\n")
    marks = tmp_path / "marks.jsonl"
    marks.write_text("previous run\n")
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "xdist.plugin",
        "-p",
        "lesstests_marks",
        "-n",
        "2",
        "--lesstests-marks",
        str(marks),
    ]
    environment = {**os.environ, "PYTHONPATH": str(Watch.plugin_folder()), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    result = subprocess.run(command, cwd=tmp_path, env=environment, capture_output=True, text=True)
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "xdist" in result.stderr
    assert marks.read_text() == "previous run\n"


def test_a_busy_port_closes_the_new_log(api: Address, tmp_path: Path) -> None:
    watch = Watch(api, Address("127.0.0.1", 1), tmp_path)
    with pytest.raises(OSError), watch:
        pytest.fail("The port is already in use")
    watch._log.fail("late")  # noqa: SLF001
    assert (tmp_path / "exchanges.jsonl").read_text() == ""


def test_a_late_answer_belongs_to_the_test_that_sent_the_request(
    api: Address, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    received = []
    reply = _Api.do_POST

    def after_test(handler: _Api) -> None:
        received.append(time.time_ns())
        reply(handler)

    monkeypatch.setattr(_Api, "do_POST", after_test)
    with (
        Watch(Address("127.0.0.1", 0), api, tmp_path) as watch,
        urllib.request.urlopen(f"http://127.0.0.1:{watch.port}/pets", data=b"") as answer,
    ):
        assert answer.status == 201
    boundary = received[0]
    join = SuiteJoin([Mark("sender", 0, boundary, "passed"), Mark("next", boundary + 1, time.time_ns(), "passed")])
    exchanges = tmp_path / "exchanges.jsonl"
    assert [call.test for call in join.recording(exchanges).calls] == ["sender"]
    row = json.loads(exchanges.read_text())
    assert 0 < row["sent_ns"] <= boundary < row["ns"]


def test_a_late_answer_does_not_move_an_unowned_request_into_a_test(tmp_path: Path) -> None:
    join = SuiteJoin([Mark("test", 10, 20, "passed"), Mark("later", 30, 40, "passed")])
    rows = [dict(json.loads(_exchange(answer)), sent_ns=sent) for sent, answer in [(9, 15), (21, 35), (20, 45)]]
    rows.append(json.loads(_exchange(32)))
    (tmp_path / "exchanges.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    head, count = join.write(tmp_path)
    assert (head.unowned, count, join.unanswered) == (2, 2, 0)
    assert [c.test for c in SuiteRecording.load(tmp_path / "suite.jsonl").calls] == ["test", "later"]


def test_a_failed_write_after_an_answer_is_not_another_request(
    api: Address, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disconnected(*args: object) -> None:
        raise BrokenPipeError("client timed out")

    monkeypatch.setattr(proxy._ForwardingHandler, "_send_response", disconnected)
    with Watch(Address("127.0.0.1", 0), api, tmp_path) as watch, pytest.raises(ConnectionError):
        urllib.request.urlopen(f"http://127.0.0.1:{watch.port}/pets", data=b"")
    join = SuiteJoin([Mark("sender", 0, time.time_ns(), "passed")])
    recording = join.run_folder(tmp_path)
    assert (len(recording.calls), recording.unowned, join.unanswered) == (1, 0, 0)
    assert "client timed out" in (tmp_path / "exchanges.jsonl").read_text()


def test_watch_requires_a_clean_end_even_when_reusing_an_old_folder(tmp_path: Path) -> None:
    address = Address("127.0.0.1", 0)
    exchanges = tmp_path / "exchanges.jsonl"
    join = SuiteJoin([])
    for _ in range(2):
        with Watch(address, address, tmp_path) as watch:
            watch._log.fail("first")  # noqa: SLF001
            with pytest.raises(ValueError, match="interrupted|disk"):
                join.write(tmp_path)
            watch._log.fail("second")  # noqa: SLF001
        join.write(tmp_path)
        assert join.unanswered == 2
        if os.name == "posix":
            assert (tmp_path / "exchanges.jsonl.status").stat().st_mode & 0o077 == 0
    exchanges.write_bytes(exchanges.read_bytes().splitlines(keepends=True)[0])
    with pytest.raises(ValueError, match="exchanges.jsonl"):
        join.write(tmp_path)
    (tmp_path / "exchanges.jsonl.status").unlink()
    join.write(tmp_path)
    assert join.unanswered == 1


def test_a_failed_start_does_not_truncate_the_exchange_log(tmp_path: Path) -> None:
    address = Address("127.0.0.1", 0)
    exchanges = tmp_path / "exchanges.jsonl"
    exchanges.write_text("keep this")
    (tmp_path / "exchanges.jsonl.status").mkdir()
    with pytest.raises(OSError), Watch(address, address, tmp_path):
        pass
    assert exchanges.read_text() == "keep this"


def test_pytest_marks_need_a_clean_finish_and_matching_rows(tmp_path: Path) -> None:
    path = tmp_path / "marks.jsonl"
    command = [sys.executable, "-m", "pytest", "-q", "-p", "lesstests.suite.plugin", "--lesstests-marks", path]
    suite = tmp_path / "test_api.py"
    suite.write_text("def test_one(): pass\ndef test_two(): assert False\n")
    assert subprocess.run(command, cwd=tmp_path, check=False).returncode == 1
    assert len(SuiteJoin.read(path).marks) == 2
    if os.name == "posix":
        assert (tmp_path / "marks.jsonl.status").stat().st_mode & 0o077 == 0
    original = path.read_bytes()
    for changed in (original.splitlines(keepends=True)[0], original.replace(b"test_one", b"test_new")):
        path.write_bytes(changed)
        with pytest.raises(ValueError, match="marks.jsonl"):
            SuiteJoin.read(path)
    suite.write_text("import os\ndef test_one(): pass\ndef test_two(): os._exit(7)\n")
    assert subprocess.run(command, cwd=tmp_path, check=False).returncode == 7
    assert len(path.read_text().splitlines()) == 1
    with pytest.raises(ValueError, match="interrupted|disk"):
        SuiteJoin.read(path)


def test_join_warns_if_a_finished_watch_has_no_matching_requests(
    tmp_path: Path, api: Address, capsys: pytest.CaptureFixture[str]
) -> None:
    _marks(tmp_path / "marks.jsonl", Mark("early", 0, 1, "passed"))
    with (
        Watch(Address("127.0.0.1", 0), api, tmp_path) as watch,
        urllib.request.urlopen(f"http://127.0.0.1:{watch.port}/pets", data=b"") as answer,
    ):
        assert answer.status == 201
    cli.main(["join", "--run", str(tmp_path)])
    assert "same run" in capsys.readouterr().err
    (tmp_path / "exchanges.jsonl.status").unlink()
    cli.main(["join", "--run", str(tmp_path)])
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("test", ["one\ntwo", "one\r", "one\u2028two", " "])
def test_join_refuses_ids_that_reduce_cannot_read(tmp_path: Path, test: str) -> None:
    path = tmp_path / "marks.jsonl"
    path.write_text(json.dumps({"test": test, "start_ns": 1, "end_ns": 2, "outcome": "passed"}) + "\n")
    with pytest.raises(ValueError, match="one line"):
        SuiteJoin.read(path)


@pytest.mark.parametrize("exit_code", [1, 124])
def test_join_points_to_a_failed_jvm_build_before_the_first_mark(tmp_path: Path, exit_code: int) -> None:
    """Check the build output first when a JVM failed before writing any marks."""
    (tmp_path / "lesstests.jar").touch()
    (tmp_path / "build.status").write_text(f"{exit_code}\n")
    (tmp_path / "exchanges.jsonl").touch()
    with pytest.raises(SystemExit, match=f"build exited with {exit_code}.*build log"):
        cli.main(["join", "--run", str(tmp_path)])
    assert not (tmp_path / "suite.jsonl").exists()
