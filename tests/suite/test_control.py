import http.client
import json
import shlex
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.suite.watch import MARKS, SuiteJoin, Watch

LOCAL = Address("127.0.0.1", 0)


def _mark(watch: Watch, event: str, name: str | bytes = "a", **headers: str) -> int:
    assert watch.control_port
    connection = http.client.HTTPConnection(LOCAL.host, watch.control_port, timeout=3)
    try:
        connection.request("POST", f"/{event}", name.encode() if isinstance(name, str) else name, headers)
        return connection.getresponse().status
    finally:
        connection.close()


def test_control_announces_close_before_the_next_mark(tmp_path: Path) -> None:
    with Watch(LOCAL, LOCAL, tmp_path, control=0) as watch:
        assert watch.control_port
        address = (LOCAL.host, watch.control_port)
        with socket.create_connection(address, timeout=3) as client:
            for event in ("start", "passed"):
                request = (
                    f"POST /{event} HTTP/1.1\r\nHost: {LOCAL.host}:{watch.control_port}\r\n"
                    "Connection: keep-alive\r\nContent-Length: 3\r\n\r\nabc"
                )
                client.sendall(request.encode())
                reply = http.client.HTTPResponse(client)
                reply.begin()
                assert reply.status == 204
                assert reply.read() == b""
                if reply.getheader("Connection") == "close":
                    assert client.recv(1) == b""
                    if event == "start":
                        assert _mark(watch, "passed", "abc") == 204
                    break
    assert SuiteJoin.read(tmp_path / MARKS).marks[0].outcome == "passed"


@pytest.fixture
def delayed() -> Iterator[tuple[Address, threading.Event, threading.Event]]:
    arrived, release = threading.Event(), threading.Event()

    class Api(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            arrived.set()
            assert release.wait(5)
            self.send_response(204)
            self.end_headers()

    with ThreadingHTTPServer((LOCAL.host, 0), Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield Address(LOCAL.host, server.server_port), arrived, release
        finally:
            release.set()
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("marked", [True, False])
def test_control_uses_request_time_even_when_an_answer_arrives_in_a_later_test(
    tmp_path: Path, delayed: tuple[Address, threading.Event, threading.Event], marked: bool
) -> None:
    api, arrived, release = delayed
    with Watch(LOCAL, api, tmp_path, control=0) as watch:
        if marked:
            assert _mark(watch, "start", "a #猫") == 204
        client = http.client.HTTPConnection(LOCAL.host, watch.port, timeout=3)
        client.request("GET", "/slow")
        assert arrived.wait(3)
        if marked:
            assert _mark(watch, "failed", "a #猫") == 204
        assert _mark(watch, "start", "b") == 204
        release.set()
        assert client.getresponse().status == 204
        client.close()
        assert _mark(watch, "passed", "b") == 204
        assert _mark(watch, "start", "c") == 204
        assert _mark(watch, "skipped", "c") == 204
        with pytest.raises(ValueError, match="still running"):
            SuiteJoin.read(tmp_path / MARKS)
    recording = SuiteJoin.read(tmp_path / MARKS).run_folder(tmp_path)
    assert recording.outcomes == ({"a #猫": "failed"} if marked else {}) | {"b": "passed", "c": "skipped"}
    assert [call.test for call in recording.calls] == (["a #猫"] if marked else [])
    assert recording.unowned == int(not marked)
    assert len((tmp_path / "exchanges.jsonl").read_text().splitlines()) == 1


@pytest.mark.parametrize(
    ("events", "error"),
    [
        ([("start", "a"), ("start", "b")], "overlap"),
        ([("start", "a"), ("passed", "b")], "does not match"),
        ([("passed", "a")], "does not match"),
        ([("start", "a"), ("failed", "a"), ("start", "a")], "Duplicate"),
        ([("start", "a\nb")], "id"),
        ([("start", "")], "id"),
        ([("start", " a")], "id"),
        ([("start", b"\xff")], "UTF"),
        ([("end", "a")], "outcome"),
    ],
)
def test_invalid_control_run_cannot_be_joined(
    tmp_path: Path, events: list[tuple[str, str | bytes]], error: str
) -> None:
    with pytest.raises(ValueError, match=error), Watch(LOCAL, LOCAL, tmp_path, control=0) as watch:
        for event, name in events[:-1]:
            assert _mark(watch, event, name) == 204
        assert _mark(watch, *events[-1]) >= 400
        assert _mark(watch, "start", "fresh") >= 400
    with pytest.raises(ValueError, match=error):
        SuiteJoin.read(tmp_path / MARKS)


@pytest.mark.parametrize("started", [True, False])
def test_missing_marks_stop_watch_and_join(tmp_path: Path, started: bool, capsys: pytest.CaptureFixture[str]) -> None:
    error = "no end" if started else "No test"
    with pytest.raises(ValueError, match=error), Watch(LOCAL, LOCAL, tmp_path, control=0) as watch:
        if started:
            assert _mark(watch, "start") == 204
    with pytest.raises(SystemExit):
        cli.main(["join", "--run", str(tmp_path)])
    assert error in capsys.readouterr().err
    assert not (tmp_path / "suite.jsonl").exists()


def test_control_rejects_browser_and_foreign_host_requests(tmp_path: Path) -> None:
    with Watch(LOCAL, LOCAL, tmp_path, control=0) as watch:
        assert _mark(watch, "start", Origin="https://example.invalid") == 403
        assert _mark(watch, "start", Host="example.invalid") == 403
        assert _mark(watch, "start") == 204
        assert _mark(watch, "passed") == 204
    assert json.loads((tmp_path / MARKS).read_text())["test"] == "a"


def test_unittest_suite_records_and_repairs_without_a_plugin(
    tmp_path: Path, delayed: tuple[Address, threading.Event, threading.Event]
) -> None:
    api, _, release = delayed
    release.set()
    runner = tmp_path / "suite.py"
    runner.write_text(
        """
import http.client
import sys
import unittest
import xml.etree.ElementTree as ET

api, control, report, *ids = sys.argv[1:]
xml = ET.Element("testsuite")


class Api(unittest.TestCase):
    def test_pets(self):
        client = http.client.HTTPConnection("127.0.0.1", int(api))
        self.addCleanup(client.close)
        client.request("GET", "/pets")
        self.assertEqual(client.getresponse().status, 204)

    def test_copy(self):
        self.test_pets()


def mark(event):
    if int(control):
        client = http.client.HTTPConnection("127.0.0.1", int(control))
        client.request("POST", "/" + event, test)
        assert client.getresponse().status == 204
        client.close()


for test in ids:
    cls, name = test.split("#")
    mark("start")
    case = ET.SubElement(xml, "testcase", classname=cls, name=name)
    result = Api(name).run()
    if not result.wasSuccessful():
        ET.SubElement(case, "failure")
    mark("passed" if result.wasSuccessful() else "failed")
ET.ElementTree(xml).write(report)
"""
    )
    with Watch(LOCAL, api, tmp_path, control=0) as watch:
        subprocess.run(
            [
                sys.executable,
                "suite.py",
                str(watch.port),
                str(watch.control_port),
                "all.xml",
                "Api#test_pets",
                "Api#test_copy",
            ],
            cwd=tmp_path,
            check=True,
            timeout=10,
        )
    cli.main(["join", "--run", str(tmp_path)])
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path)])
    cli.main(
        [
            "repair",
            "--cwd",
            str(tmp_path),
            "--order",
            str(tmp_path / "order.txt"),
            "--kept",
            str(tmp_path / "cover.txt"),
            "--ids",
            "junit",
            "--run",
            f"{shlex.quote(sys.executable)} suite.py {api.port} 0 {{report}} {{tests}}",
            "--out",
            str(tmp_path / "checked"),
        ]
    )
    assert (tmp_path / "order.txt").read_text().splitlines() == ["Api#test_pets", "Api#test_copy"]
    summary = json.loads((tmp_path / "checked" / "repair.json").read_text())
    assert summary["kept"] == 1
    assert summary["final_runs"] == [[], []]


def test_stop_counts_a_request_still_waiting_for_headers(
    tmp_path: Path, delayed: tuple[Address, threading.Event, threading.Event]
) -> None:
    api, arrived, release = delayed
    with Watch(LOCAL, api, tmp_path, control=0) as watch:
        assert _mark(watch, "start") == 204
        client = http.client.HTTPConnection(LOCAL.host, watch.port, timeout=3)
        client.request("GET", "/slow")
        assert arrived.wait(3)
        assert _mark(watch, "passed") == 204
    release.set()
    assert client.getresponse().status == 204
    client.close()
    join = SuiteJoin.read(tmp_path / MARKS)
    (call,) = join.run_folder(tmp_path).calls
    assert (call.test, call.method, call.target, call.status) == ("a", "GET", "/slow", None)
    assert join.unanswered == 1


def test_stop_counts_a_pending_worker_request_with_its_source(
    tmp_path: Path, delayed: tuple[Address, threading.Event, threading.Event]
) -> None:
    api, arrived, release = delayed
    with Watch(LOCAL, api, tmp_path, workers=1) as watch:
        port = int(watch.urls[1].rsplit(":", 1)[1])
        client = http.client.HTTPConnection(LOCAL.host, port, timeout=3)
        client.request("GET", "/slow")
        assert arrived.wait(3)
    release.set()
    assert client.getresponse().status == 204
    client.close()
    row = json.loads((tmp_path / "exchanges.jsonl").read_text())
    assert row["worker"] == "gw0"
    assert row["port"] == port
    assert "Recording stopped" in row["error"]


def test_bad_control_port_preserves_existing_recording(tmp_path: Path) -> None:
    log = tmp_path / "exchanges.jsonl"
    status = tmp_path / "exchanges.jsonl.status"
    log.write_text("original")
    status.write_text("finished")
    with pytest.raises(ValueError, match="--control"):
        Watch(LOCAL, LOCAL, tmp_path, control=-1)
    assert log.read_text() == "original"
    assert status.read_text() == "finished"


@pytest.mark.parametrize(
    "arguments",
    [
        ["--listen", "0", "--upstream", "1", "--control", "65536"],
        ["--listen", "1234", "--upstream", "1", "--control", "1234"],
        ["--service", "a", "1234", "1", "--service", "b", "1234", "2"],
    ],
)
def test_invalid_ports_stop_before_building_the_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str]
) -> None:
    from lesstests.suite.jvm import Listener

    monkeypatch.setattr(Listener, "build", lambda *args: pytest.fail("Started the listener build"))
    with pytest.raises(SystemExit):
        cli.main(["watch", "--runner", "junit", "--out", str(tmp_path), *arguments])
    assert not list(tmp_path.iterdir())
