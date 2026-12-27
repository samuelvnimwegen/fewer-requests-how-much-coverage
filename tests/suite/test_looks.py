import gzip
import json
import shlex
import sys
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from lesstests.cli import main
from lesstests.record.proxy import Address
from lesstests.repair.runner import JUnitReport, PytestIds
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.replay import Probe, Replay


def test_edits_group_repeated_fields_without_damaging_siblings() -> None:
    data = b'[{"a":1, "b":2, "c":3}, {"b":4, "a":5, "c":6}]'
    call = Call("one", "GET", "/x?command=open", 200, answer_body=gzip.compress(data))
    status, empty, values, missing = Probe.groups(0, "GET /x", call)
    assert status.changes[0].command == "open"
    assert len(values.changes) == len(missing.changes) == 3
    for group, expected in [
        (empty, []),
        (values, [{"a": 2, "b": 3, "c": 4}, {"b": 5, "a": 6, "c": 7}]),
        (missing, [{}, {}]),
        (Probe(0, missing.changes[:2]), [{"c": 3}, {"c": 6}]),
    ]:
        response = group.apply(call.exchange)
        assert response and json.loads(response.body.data) == expected
    assert missing.apply(Call("one", "GET", "/x?command=open", 200, answer_body=b'{"a":3}').exchange) is None


def test_sorted_query_body_and_sequence() -> None:
    with Replay() as replay:
        replay.calls = [Call("one", "POST", "/x?b=1&a=&b=2", 201, b"abc", b"ok")]
        connection = HTTPConnection("127.0.0.1", replay.port, timeout=3)
        try:
            for path, body, expected in [
                ("/x?b=2&a=&b=1", b"abc", 201),
                ("/x?a=&b=1&b=2", b"abd", 502),
                ("/x?b=1&b=2", b"abc", 502),
                ("/x?b=2&a=&b=2", b"abc", 502),
            ]:
                replay.reset()
                connection.request("POST", path, body)
                answer = connection.getresponse()
                assert answer.status == expected
                answer.read()
                assert replay.diverged == (expected == 502)
            replay.reset()
            for code in (201, 502):
                connection.request("POST", "/x?b=1&a=&b=2", b"abc")
                answer = connection.getresponse()
                assert answer.status == code
                answer.read()
            assert replay.diverged
        finally:
            connection.close()


@pytest.mark.parametrize("chunked", [False, True])
def test_upstream_preserves_real_headers_and_checks_status(chunked: bool) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("X-Test", "present")
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.write(b"a\r\nplain text\r\n0\r\n\r\n" if chunked else b"plain text")

    with HTTPServer(("127.0.0.1", 0), Handler) as server, Replay(Address("127.0.0.1", server.server_port)) as replay:
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        connection = HTTPConnection("127.0.0.1", replay.port, timeout=3)
        try:
            call = Call("one", "GET", "/x", 200, answer_body=b"plain text")
            replay.calls = [call, Call("one", "GET", "/x", 201)]
            replay.probe = list(Probe.groups(0, "GET /x", call))[1]
            connection.request("GET", "/x")
            answer = connection.getresponse()
            assert answer.getheader("X-Test") == "present"
            assert answer.read() == b""
            connection.request("GET", "/x")
            assert connection.getresponse().status == 502
            assert replay.diverged
        finally:
            connection.close()
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("tag", ["skipped", "error"])
def test_strict_report_leaves_out_errors_or_skips(tmp_path: Path, tag: str) -> None:
    report = JUnitReport(tmp_path / "report.xml")
    report.path.write_text(f'<testcase classname="a" name="test"><{tag}/></testcase>')
    assert report.red(["a.py::test"], PytestIds(), strict=True) is None
    assert report.red(["a.py::test"], PytestIds()) == {"a.py::test"}


def test_cli_isolates_a_checked_field(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("""
import json, os, urllib.request

def test_one():
    with urllib.request.urlopen(os.environ['BASE'] + '/x') as response:
        assert json.load(response)['b'] == 2
""")
    test = "test_api.py::test_one"
    path = tmp_path / "suite.jsonl"
    SuiteRecording([test], {test: "passed"}, [Call(test, "GET", "/x", 200, answer_body=b'{"a":1,"b":2}')]).save(path)
    out = tmp_path / "result"
    command = shlex.quote(sys.executable) + " -m pytest -q {tests} --junitxml={report}"
    main(
        [
            "looks",
            "--run",
            command,
            "--cwd",
            str(tmp_path),
            "--recording",
            str(path),
            "--out",
            str(out),
            "--url-env",
            "BASE",
        ]
    )
    result = json.loads((out / "looks.json").read_text())
    row = result["tests"][test]
    assert result["runs"] == 9
    assert row["untried"] == 0
    assert row["outcomes"] == {"passed": 2}
    assert [(c["change"], c["path"]) for c in row["checks"]] == [
        ("status", []),
        ("wrong value.number", ["b"]),
        ("missing field", ["b"]),
    ]
    assert "wrong value.number" in (out / "looks.md").read_text()
    assert (out / "looks.md").stat().st_mode & 0o777 == 0o600


def test_divergence_instability_and_limits(tmp_path: Path) -> None:
    (tmp_path / "runner.py").write_text("""
import os, sys, json, pathlib, http.client
test = pathlib.Path(sys.argv[1]).read_text().strip().split('#')[1]
c = http.client.HTTPConnection('127.0.0.1', int(os.environ['API_PORT']))
c.request('GET', '/start' if test != 'random' else '/random')
answer = c.getresponse()
data = json.load(answer)
failed = answer.status != 200
if test == 'carry':
    c.request('GET', '/item/' + str(data.get('id')))
    failed |= c.getresponse().status != 200
if test == 'unstable':
    marker = pathlib.Path('marker')
    failed = marker.exists()
    marker.touch()
tag = '<failure/>' if failed else ''
pathlib.Path(sys.argv[2]).write_text(f'<testcase classname="T" name="{test}">{tag}</testcase>')
""")
    tests = ["T#" + t for t in ("random", "unstable", "carry", "stable", "excluded", "none")]
    calls = [Call(t, "GET", "/start", 200, answer_body=b'{"id":7}') for t in tests[:-1]]
    calls.insert(3, Call("T#carry", "GET", "/item/7", 200))
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed") | {"T#excluded": "skipped"}, calls).save(path)
    command = shlex.quote(sys.executable) + " runner.py {file} {report}"
    out = tmp_path / "out"
    main(
        [
            "looks",
            "--run",
            command,
            "--cwd",
            str(tmp_path),
            "--recording",
            str(path),
            "--out",
            str(out),
            "--ids",
            "junit",
            "--max-runs",
            "12",
        ]
    )
    result = json.loads((out / "looks.json").read_text())
    assert result["runs"] == 12
    rows = result["tests"]
    assert rows["T#random"]["reason"] == "unchanged replay: replay diverged"
    assert rows["T#unstable"]["reason"] == "unchanged replay: failed"
    assert rows["T#excluded"]["reason"] == "did not pass"
    assert rows["T#none"]["reason"] == "no requests"
    assert rows["T#carry"]["outcomes"] == {"replay diverged": 2}
    assert [c["change"] for c in rows["T#carry"]["checks"]] == ["status"]
    assert rows["T#carry"]["untried"] == 1
    assert rows["T#stable"]["untried"] == 1


def test_a_suite_that_never_uses_the_address_stops_early(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Requirement: an in process suite hears why nothing was tried and does not use up the run limit."""
    (tmp_path / "test_api.py").write_text("import pytest\n@pytest.mark.parametrize('n', range(8))\ndef test_a(n): pass")
    tests = [f"test_api.py::test_a[{n}]" for n in range(8)]
    path = tmp_path / "suite.jsonl"
    calls = [Call(test, "GET", "/x", 200, answer_body=b'{"a":1}') for test in tests]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(path)
    command = shlex.quote(sys.executable) + " -m pytest -q {tests} --junitxml={report}"
    out = tmp_path / "out"
    main(["looks", "--run", command, "--cwd", str(tmp_path), "--recording", str(path), "--out", str(out)])
    output = capsys.readouterr().out
    assert "5 runs" in output
    assert "5 (unchanged replay: no request arrived), 3 (not tried)" in output
    assert "No request arrived at the address in API_PORT." in output
    assert "Raise --max-runs" not in (out / "looks.md").read_text()


def test_compressed_empty_body_does_not_get_an_empty_body_edit() -> None:
    call = Call("one", "GET", "/x", 200, answer_body=gzip.compress(b""))
    assert [g.changes[0].change for g in Probe.groups(0, "GET /x", call)] == ["status"]


def test_a_passing_group_needs_one_run_for_many_fields() -> None:
    from lesstests.suite.looks import Evidence

    call = Call("one", "GET", "/x", 200, answer_body=json.dumps(dict.fromkeys(range(50), 0)).encode())
    status, values, fields = Probe.groups(0, "GET /x", call)
    row = Evidence("one")
    for run, probe in enumerate((status, values, fields), 1):
        row.record(probe, "passed", run)
    assert row.counts == {"passed": 1, "passed together": 100}
    assert not row.groups and not row.checks


def test_looks_hides_credentials_without_changing_the_evidence(tmp_path: Path) -> None:
    from lesstests.repair.runner import CommandRunner
    from lesstests.suite.looks import Evidence, Looks

    name = "test_one[password=example_title]"
    call = Call(name, "GET", "/x?token=example_query&command=example_query", 200)
    study = Looks(CommandRunner("unused", tmp_path, PytestIds()), Replay(), "API_PORT", False)
    study.recording = SuiteRecording([name], {name: "passed"}, [call])
    row = Evidence(name)
    row.record(next(Probe.groups(0, "GET /x", call)), "failed", 1)
    study._write(tmp_path, "digest", [row], 1)
    text = (tmp_path / "looks.md").read_text()
    assert "hidden" in text and "example_" not in text
    data = json.loads((tmp_path / "looks.json").read_text())
    assert data["tests"][name]["checks"][0]["command"] == "example_query"


@pytest.mark.parametrize(
    ("recorded", "requested", "status"),
    [
        ("//old/x", "//other/x", 502),
        ("//old/x", "/x", 502),
        ("/x", "//other/x", 502),
        ("//old/x?b=1&a=2", "//old/x?a=2&b=1", 201),
        ("https://api.example//old/x", "//old/x", 201),
        ("//old/x", "http://api.example//other/x", 502),
        ("//old/x", "//old%2Fx", 502),
    ],
)
def test_replay_preserves_the_full_origin_path(recorded: str, requested: str, status: int) -> None:
    with Replay() as replay:
        replay.calls = [Call("one", "GET", recorded, 201, answer_body=b"ok")]
        connection = HTTPConnection("127.0.0.1", replay.port, timeout=3)
        try:
            connection.request("GET", requested)
            response = connection.getresponse()
            assert response.status == status
            assert replay.diverged == (status == 502)
            assert replay.index == int(status == 201)
            assert response.read() == (b"ok" if status == 201 else b"")
        finally:
            connection.close()


def test_long_json_strings_do_not_need_a_regex_stack_per_character() -> None:
    import tracemalloc

    from lesstests.faults.fault_discovery import JsonDocument

    data = json.dumps({"text": "a" * 100_000 + '"\\' * 10_000, "tail": 9}).encode()
    tracing = tracemalloc.is_tracing()
    if not tracing:
        tracemalloc.start()
    try:
        doc = JsonDocument.parse(data)
        assert doc and len(doc.locations) == 3
        assert doc.text[doc.locations[-1].start : doc.locations[-1].end] == "9"
        if not tracing:
            assert tracemalloc.get_traced_memory()[1] < 16 * len(data)
    finally:
        if not tracing:
            tracemalloc.stop()


@pytest.mark.parametrize("tag", ["error", "skipped"])
@pytest.mark.parametrize(
    ("limit", "runs", "found", "stopped", "line"),
    [
        (200, 14, ["wrong value.string", "missing field"], 3, ""),
        (
            10,
            10,
            ["wrong value.string"],
            2,
            "The limit of 10 runs was reached before 5 changes were tried alone. "
            "4 of them were in a group that ended in an error or skip. "
            "Raise --max-runs and use a new output folder to try more changes.",
        ),
    ],
    ids=["all", "limit"],
)
def test_a_field_that_stops_the_test_does_not_hide_the_check_on_another_field(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    tag: str,
    limit: int,
    runs: int,
    found: list[str],
    stopped: int,
    line: str,
) -> None:
    """Requirement: A group that ends in an error or skip is split like a failure, so only single changes count."""
    (tmp_path / "runner.py").write_text(f"""
import os, sys, json, pathlib, urllib.request, urllib.error
try:
    data = json.load(urllib.request.urlopen(f"http://127.0.0.1:{{os.environ['API_PORT']}}/x"))
except urllib.error.HTTPError:
    data = {{}}
tag = '<failure/>' if data.get('name') != 'rex' else ''
if data.get('born') != '2020-01-31':
    tag = '<{tag}/>'
pathlib.Path(sys.argv[1]).write_text(f'<testcase classname="T" name="a">{{tag}}</testcase>')
""")
    path = tmp_path / "suite.jsonl"
    body = b'{"born": "2020-01-31", "name": "rex", "age": 3, "end": null}'
    SuiteRecording(["T#a"], {"T#a": "passed"}, [Call("T#a", "GET", "/x", 200, answer_body=body)]).save(path)
    out = tmp_path / "out"
    args = ["--recording", str(path), "--out", str(out), "--cwd", str(tmp_path), "--ids", "junit"]
    run = shlex.quote(sys.executable) + " runner.py {report} {file}"
    main(["looks", *args, "--run", run, "--max-runs", str(limit)])
    result = json.loads((out / "looks.json").read_text())
    row = result["tests"]["T#a"]
    assert result["runs"] == runs
    assert [(c["change"], c["path"]) for c in row["checks"]] == [(change, ["name"]) for change in found]
    assert row["outcomes"]["error or skip"] == stopped
    printed = capsys.readouterr().out
    assert line in printed and line in (out / "looks.md").read_text()
    assert ("was reached" in printed) == bool(line)


def test_parts_of_a_stopped_group_wait_for_all_groups_that_failed_or_never_ran() -> None:
    """Requirement: A small run limit goes to failed groups first and nulls stay last."""
    from lesstests.suite.looks import STOPPED, Evidence

    data = b'{"a": "x", "b": "x", "c": "x", "d": "x", "end": null}'
    status, values, missing, nulls = Probe.groups(0, "GET /x", Call("one", "GET", "/x", 200, answer_body=data))
    row = Evidence("one")
    row.groups.extend([status, missing, nulls])
    row.record(values, STOPPED, 3)
    assert [(len(g.changes), g.turn) for g in row.groups] == [(1, 0), (5, 0), (2, 1), (2, 1), (1, 2)]
    assert row.counts == {}
    stopped = row.groups[2]
    del row.groups[2]
    row.record(stopped, "failed", 4)
    assert [(g.changes, g.turn) for g in row.groups][:2] == [((c,), 0) for c in stopped.changes]


def test_large_report_puts_evidence_and_the_run_limit_before_excluded_tests(tmp_path: Path) -> None:
    from lesstests.repair.runner import CommandRunner
    from lesstests.suite.looks import Evidence, Looks

    ids = ["first", *[f"late-{i}" for i in range(100)]]
    calls = [Call(test, "GET", "/x", 200) for test in ids]
    path = tmp_path / "input.jsonl"
    SuiteRecording(ids, dict.fromkeys(ids, "passed"), calls).save(path)
    study = Looks(CommandRunner("unused", tmp_path, PytestIds(), max_runs=3), Replay(), "API_PORT", False)
    study.recording = SuiteRecording.load(path)
    rows = [Evidence(test, reason="run limit") for test in ids]
    rows[0].reason = ""
    rows[0].record(next(Probe.groups(0, "GET /x", calls[0])), "failed", 3)
    study._write(tmp_path, "digest", rows, 0)
    text = (tmp_path / "looks.md").read_text()
    top = "\n".join(text.splitlines()[:20])
    assert "100" in top and "--max-runs" in top and "--looks" in top
    assert "GET /x" in top
    assert "late-99" in text


def test_run_limit_counts_repeated_answers_and_head_without_retaining_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gzip

    from lesstests.repair.runner import CommandRunner
    from lesstests.suite.looks import Evidence, Looks

    encoded = gzip.compress(b'{"price":2}')
    calls = [
        Call("one", "GET", "/x", 200, answer_body=b'{"price":2}'),
        Call("one", "GET", "/x", 200, answer_body=encoded),
        Call("two", "GET", "/x", 200, answer_body=encoded, codings=("", "deflate")),
        Call("two", "GET", "/other?command=read", 201, answer_body=b'{"price":2}'),
        Call("two", "HEAD", "/other", 200, answer_body=b'{"price":2}'),
    ]
    path = tmp_path / "input.jsonl"
    SuiteRecording(["one", "two"], {"one": "passed", "two": "passed"}, calls).save(path)
    study = Looks(
        CommandRunner("unused {file} {report}", tmp_path, PytestIds(), max_runs=1), Replay(), "API_PORT", False
    )
    captured: list[Evidence] = []
    monkeypatch.setattr(study, "_write", lambda out, digest, rows, seconds: captured.extend(rows))
    study.run(path, tmp_path / "out")
    assert [row.remaining for row in captured] == [6, 5]
    assert all(row.reason == "run limit" and not row.groups for row in captured)


CHANGED = "answer.status != 200 or data.get('a') != 1"


@pytest.mark.parametrize(
    ("code", "missing", "stopped"),
    [
        (f"writes = not ({CHANGED})", 3, 0),
        ("writes = False", 3, 0),
        (f"tag = '<error/>' if {CHANGED} else ''", 0, 3),
        (f"tag = '<skipped/>' if {CHANGED} else ''", 0, 3),
        (f"tag, writes = '<error/>' if answer.status != 200 else '', answer.status != 200 or not ({CHANGED})", 2, 1),
        (f"name = 'other' if {CHANGED} else 'one'", 3, 0),
        (f"code = 3 if {CHANGED} else 0", 3, 0),
        ("", 0, 0),
    ],
    ids=["no report", "never a report", "error", "skip", "both", "other test", "exit code", "judged"],
)
def test_only_a_lost_report_fails_the_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], code: str, missing: int, stopped: int
) -> None:
    """Requirement: A lost report can hide a check. An error or skip after a changed answer is normal in JUnit."""
    (tmp_path / "runner.py").write_text(f"""
import os, sys, json, pathlib, http.client
c = http.client.HTTPConnection('127.0.0.1', int(os.environ['API_PORT']))
c.request('GET', '/x')
answer = c.getresponse()
data = json.load(answer)
tag, name, writes, code = '', 'one', True, 0
{code}
if writes:
    pathlib.Path(sys.argv[1]).write_text(f'<testcase classname="T" name="{{name}}">{{tag}}</testcase>')
sys.exit(code)
""")
    path, out = tmp_path / "suite.jsonl", tmp_path / "out"
    SuiteRecording(["T#one"], {"T#one": "passed"}, [Call("T#one", "GET", "/x", 200, answer_body=b'{"a":1}')]).save(path)
    command = shlex.quote(sys.executable) + " runner.py {report} {file}"
    arguments = ["looks", "--run", command, "--cwd", str(tmp_path), "--recording", str(path), "--out", str(out)]
    arguments += ["--ids", "junit"]
    lost, unjudged = "had no usable report", "ended in an error or skip and could not be judged"
    if missing:
        with pytest.raises(SystemExit) as ended:
            main(arguments)
        last = str(ended.value.code)
        assert last.startswith(f"{missing} changes {lost}")
    else:
        main(arguments)
        last = capsys.readouterr().out.splitlines()[-1]
        assert lost not in last and (unjudged in last) == bool(stopped)
    report = (out / "looks.md").read_text()
    assert (lost in report) == bool(missing) and (unjudged in report) == bool(stopped)
    if stopped:
        assert f"{stopped} change{'s' if stopped > 1 else ''} {unjudged}" in report
    assert json.loads((out / "looks.json").read_text())["tests"]


def test_a_null_gets_one_other_value_after_all_other_changes() -> None:
    """Requirement: Nulls at any depth share one last group, and only looks makes this change."""
    from lesstests.faults.fault_discovery import ResponseFaults

    data = b'{"error": null, "rows": [{"end": null, "n": 1}, {"end": null, "n": 2}], "last": [null]}'
    call = Call("one", "GET", "/x", 200, answer_body=data)
    groups = list(Probe.groups(0, "GET /x", call))
    nulls = groups[-1]
    assert [group.late for group in groups] == [False] * (len(groups) - 1) + [True]
    assert [(c.change, c.path) for c in nulls.changes] == [
        ("wrong value.null", ("error",)),
        ("wrong value.null", ("rows", None, "end")),
        ("wrong value.null", ("last", None)),
    ]
    response = nulls.apply(call.exchange)
    assert response and json.loads(response.body.data) == {
        "error": "changed",
        "rows": [{"end": "changed", "n": 1}, {"end": "changed", "n": 2}],
        "last": ["changed"],
    }
    assert "wrong value.null" not in {f.change for f in ResponseFaults("GET /x", call.exchange).families()}


@pytest.mark.parametrize(
    ("limit", "runs", "last"),
    [(11, 11, []), (12, 12, ["T#a"]), (200, 13, ["T#a", "T#b"])],
)
def test_a_check_on_null_is_found_without_taking_a_run_from_other_changes(
    tmp_path: Path, limit: int, runs: int, last: list[str]
) -> None:
    """Requirement: `get("error") is None` is a check, and the null runs come after all other runs."""
    (tmp_path / "runner.py").write_text("""
import os, sys, json, pathlib, urllib.request, urllib.error
test = pathlib.Path(sys.argv[1]).read_text().strip().split('#')[1]
try:
    data = json.load(urllib.request.urlopen(f"http://127.0.0.1:{os.environ['API_PORT']}/{test}"))
    failed = data.get('error') is not None or test == 'b' and data['n'] != 1
except (urllib.error.HTTPError, KeyError):
    failed = True
tag = '<failure/>' if failed else ''
pathlib.Path(sys.argv[2]).write_text(f'<testcase classname="T" name="{test}">{tag}</testcase>')
""")
    calls = [
        Call("T#a", "GET", "/a", 200, answer_body=b'{"error": null}'),
        Call("T#b", "GET", "/b", 200, answer_body=b'{"error": null, "n": 1}'),
    ]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(["T#a", "T#b"], {"T#a": "passed", "T#b": "passed"}, calls).save(path)
    run = shlex.quote(sys.executable) + " runner.py {file} {report}"
    out = tmp_path / "out"
    args = ["--recording", str(path), "--out", str(out), "--cwd", str(tmp_path), "--ids", "junit"]
    main(["looks", *args, "--run", run, "--max-runs", str(limit)])
    result = json.loads((out / "looks.json").read_text())
    checks = [(test, c["change"], c["run"]) for test, row in result["tests"].items() for c in row["checks"]]
    assert result["runs"] == runs
    assert [test for test, change, _ in checks if change == "wrong value.null"] == last
    assert {change for test, change, _ in checks if test == "T#b"} >= {"status", "wrong value.number", "missing field"}
    assert sum(row["untried"] for row in result["tests"].values()) == 2 - len(last)
    if last:
        pick = ["--looks", str(out / "looks.json"), "--out", str(tmp_path / "pick")]
        main(["reduce", "--recording", str(path), *pick])
        assert (tmp_path / "pick/cover.txt").read_text().split() == ["T#a", "T#b"]


def test_a_request_without_an_answer_only_leaves_out_its_own_test(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: one lost answer does not stop the check of all other tests."""
    (tmp_path / "test_api.py").write_text("""
import json, os, urllib.request

def test_one():
    with urllib.request.urlopen(os.environ['BASE'] + '/x') as response:
        assert json.load(response)['b'] == 2

def test_lost():
    pass
""")
    tests = ["test_api.py::test_one", "test_api.py::test_lost"]
    calls = [Call(tests[0], "GET", "/x", 200, answer_body=b'{"b":2}'), Call(tests[1], "GET", "/slow", None)]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls, unanswered=1).save(path)
    command = shlex.quote(sys.executable) + " -m pytest -q {tests} --junitxml={report}"
    options = ["--cwd", str(tmp_path), "--out", str(tmp_path / "out"), "--url-env", "BASE"]
    main(["looks", "--run", command, "--recording", str(path), *options])
    rows = json.loads((tmp_path / "out" / "looks.json").read_text())["tests"]
    assert rows[tests[0]]["checks"]
    assert rows[tests[1]]["reason"] == "request without an answer"
    assert "Excluded 1 (request without an answer)." in capsys.readouterr().out
