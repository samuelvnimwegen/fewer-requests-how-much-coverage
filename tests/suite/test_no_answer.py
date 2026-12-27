import json
import time
from contextlib import closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

import pytest

from lesstests.cli import main
from lesstests.record.proxy import Address
from lesstests.select.selection import CoverBudget
from lesstests.suite.har import HarImport
from lesstests.suite.items import TrafficItems
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.pick import SuitePicker
from lesstests.suite.postman import PostmanRun
from lesstests.suite.watch import Mark, SuiteJoin, Watch
from tests.suite.test_gaps import run_gaps


def test_a_real_502_and_no_answer_need_different_tests(tmp_path: Path) -> None:
    tests = ["late", "closed", "server"]
    target = "/pets?command=add"
    data = b'{"value":7}' + b" " * 5000
    calls = [Call(test, "POST", target, status, data) for test, status in zip(tests, [None, None, 502], strict=True)]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls, unanswered=2).save(path)
    suite = SuiteRecording.load(path)
    assert suite.calls == calls
    assert suite.unanswered == 2
    coverage = TrafficItems(suite)
    assert coverage.per_test["late"].items == {
        ("operation", "POST /pets"),
        ("status", "POST /pets", "no answer"),
        ("parameter", "POST /pets", "command"),
        ("commands", "POST /pets", "add"),
        ("fields", "POST /pets", ".value"),
    }
    assert coverage.per_test["late"] == coverage.per_test["closed"]
    assert ("status", "POST /pets", "502") in coverage.per_test["server"].items
    pick = SuitePicker(suite).pick(CoverBudget())
    assert len(pick.tests) == 2 and "server" in pick.tests
    main(["reduce", "--recording", str(path), "--out", str(tmp_path), "--report"])
    assert (tmp_path / "cover.txt").read_text().splitlines() == pick.tests
    assert "no answer" in (tmp_path / "report.md").read_text()


def test_only_the_owned_request_with_a_known_target_can_be_kept(tmp_path: Path) -> None:
    row = {"ns": 21, "method": "POST", "target": "/pets", "request_body": "e30=", "error": "closed"}
    rows = [dict(row, sent_ns=10), row, dict(row, sent_ns=12, answered=True), {"ns": 15, "error": "legacy"}]
    (tmp_path / "exchanges.jsonl").write_text("".join(json.dumps(item) + "\n" for item in rows))
    join = SuiteJoin([Mark("case", 10, 20, "passed")])
    head, count = join.write(tmp_path)
    assert (head.unanswered, count, join.with_requests) == (3, 1, {"case"})
    assert (head.unowned, join.retried) == (0, 0)
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert suite.calls == [Call("case", "POST", "/pets", None, b"{}")]


def test_gaps_counts_the_query_but_no_default_response(tmp_path: Path) -> None:
    doc = """
openapi: 3.1.0
paths:
  /pets:
    get:
      parameters: [{in: query, name: q}]
      responses: {default: {}}
"""
    output = run_gaps(tmp_path, doc, [Call("green", "GET", "/pets?q=x", None)])
    result = json.loads(output.read_text())
    assert result["operation"]["passed"] == result["query"]["passed"] == 1
    assert result["status"]["never"] == [{"operation": "GET /pets", "status": "default"}]


def test_looks_explains_why_it_cannot_replay_an_unanswered_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "suite.jsonl"
    SuiteRecording(["a"], {"a": "passed"}, [Call("a", "GET", "/x", None)], unanswered=1).save(path)
    out = tmp_path / "out"
    with pytest.raises(SystemExit):
        main(["looks", "--recording", str(path), "--out", str(out), "--run", "unused {tests} {report}"])
    assert "cannot replay a request without an answer" in capsys.readouterr().err
    assert not out.exists()


def test_postman_can_store_a_call_without_an_answer() -> None:
    row = {"method": "GET", "target": "/pets", "status": None}
    visit = {"position": 0, "iteration": 0, "assertions": 0, "sent": True, "failed": True, "calls": [row]}
    suite = PostmanRun(["a"], [visit]).recording
    assert suite.unanswered == 1
    assert suite.calls == [Call("a", "GET", "/pets", None)]
    assert suite.outcomes == {"a": "failed"}


def test_har_keeps_sent_fields_but_does_not_make_an_unanswered_page_pass(tmp_path: Path) -> None:

    request = {"method": "POST", "url": "https://example.test/x", "postData": {"text": "sent"}}
    entry = {"pageref": "a", "request": request, "response": {"status": None}}
    source = tmp_path / "input.har"
    source.write_text(json.dumps({"log": {"pages": [{"id": "a"}], "entries": [entry]}}))
    suite = HarImport().read(source)
    assert suite.calls == [Call("a", "POST", "/x", None, b"sent")]
    assert suite.outcomes == {"a": "failed"}
    assert suite.unanswered == 1


def test_daily_only_uses_a_matching_status_as_a_witness(tmp_path: Path) -> None:
    tests = ["lost", "duplicate", "real"]
    marks = [
        {"test": test, "start_ns": i * 5 + 1, "end_ns": i * 5 + 3, "outcome": "passed", "source": "a" * 64}
        for i, test in enumerate(tests)
    ]
    rows = [
        {"ns": mark["start_ns"], "method": "POST", "target": "/pets", **outcome}
        for mark, outcome in zip(marks, [{"error": "closed"}, {"error": "late"}, {"status": 502}], strict=True)
    ]
    for name, records in [("marks", marks), ("exchanges", rows)]:
        (tmp_path / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records))
    pick = tmp_path / "pick"
    main(["join", "--run", str(tmp_path)])
    main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(pick)])
    plan = tmp_path / "daily.json"
    main(["daily", "--run", str(tmp_path), "--kept", str(pick / "cover.txt"), "--out", str(plan)])
    assert json.loads(plan.read_text())["dropped"] in ({"lost": ["duplicate"]}, {"duplicate": ["lost"]})


def test_unanswered_cannot_claim_answer_fields_and_old_codes_stay_distinct() -> None:
    with pytest.raises(ValueError, match="answer body"):
        Call("a", "GET", "/x", None, answer_body=b'{"price": 7}')
    suite = SuiteRecording(["a"], {"a": "passed"}, [Call("a", "GET", "/x", 0)], unanswered=3)
    assert TrafficItems(suite).per_test["a"].items == {("operation", "GET /x"), ("status", "GET /x", "0")}


def test_watch_distinguishes_missing_answers_from_server_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, bytes]] = []
    release = Event()
    raised = Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            seen.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            if self.path == "/late":
                release.wait(5)
                return
            if self.path == "/closed":
                self.close_connection = True
                return
            if self.path == "/exception":
                raise RuntimeError("expected")
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()

    class Server(ThreadingHTTPServer):
        def handle_error(self, request: object, client_address: object) -> None:
            raised.set()

    names = ["late", "closed", "exception", "server"]
    marks = []
    host = "127.0.0.1"
    with Server((host, 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            watch = Watch(Address(host, 0), Address(host, server.server_port), tmp_path)
            monkeypatch.setattr(watch._proxy, "_timeout", 0.5)  # noqa: SLF001
            with watch:
                for name in names:
                    start = time.time_ns()
                    with closing(HTTPConnection(host, watch.port, timeout=4)) as client:
                        client.request(
                            "POST", "/" + name, b"sent", {"X-Private": "omit-me", "Content-Encoding": "deflate"}
                        )
                        response = client.getresponse()
                        assert response.status == 502
                        response.read()
                    marks.append(Mark(name, start, time.time_ns(), "passed"))
                    release.set()
        finally:
            release.set()
            server.shutdown()
            thread.join()
    assert raised.is_set()
    assert seen == [("/" + name, b"sent") for name in names]
    assert "omit-me" not in (tmp_path / "exchanges.jsonl").read_text()
    suite = SuiteJoin(marks).run_folder(tmp_path)
    assert suite.unanswered == 3
    assert suite.calls == [
        Call(name, "POST", "/" + name, 502 if name == "server" else None, b"sent", codings=("deflate", ""))
        for name in names
    ]
    assert SuitePicker(suite).pick(CoverBudget()).tests == names


def test_why_names_an_unanswered_request(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "suite.jsonl"
    SuiteRecording(["a"], {"a": "passed"}, [Call("a", "GET", "/x", None)], unanswered=1).save(path)
    main(["reduce", "--recording", str(path), "--out", str(tmp_path)])
    main(["why", "a", "--recording", str(path), "--pick", str(tmp_path)])
    assert "1. GET /x no answer" in capsys.readouterr().out


def test_why_finds_a_javascript_test_by_its_readable_title(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: a title copied from the runner output finds the test, although its id is encoded."""
    test = "jest#src%2Fapi.test.ts/users/reads%20one%20user@1"
    path = tmp_path / "suite.jsonl"
    SuiteRecording([test], {test: "passed"}, [Call(test, "GET", "/x", 200)]).save(path)
    main(["reduce", "--recording", str(path), "--out", str(tmp_path)])
    main(["why", "reads one user", "--recording", str(path), "--pick", str(tmp_path)])
    assert test in capsys.readouterr().out
