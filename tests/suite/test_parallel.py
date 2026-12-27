import json
import os
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.plugin.lesstests_inprocess import Recorder
from lesstests.suite.plugin.lesstests_marks import MarkWriter, WorkerLog
from lesstests.suite.watch import Mark, SuiteJoin, Watch


def test_join_uses_worker_and_time_even_when_another_worker_started_later(tmp_path: Path) -> None:
    marks = [
        {"test": "a", "start_ns": 10, "end_ns": 30, "worker": "gw0", "outcome": "passed"},
        {"test": "b", "start_ns": 20, "end_ns": 40, "worker": "gw1", "outcome": "failed"},
        {"test": "c", "start_ns": 35, "end_ns": 45, "worker": "gw0", "outcome": "passed"},
    ]
    rows = [
        {"worker": "gw1", "ns": 20},
        {"worker": "gw0", "ns": 30},
        {"worker": "gw0", "ns": 32},
        {"worker": "gw0", "ns": 36},
        {"worker": "gw2", "ns": 25},
        {"ns": 25},
        {"ns": 25, "worker": "gw1", "error": "broken"},
    ]
    (tmp_path / "marks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in reversed(marks)))
    call = {"method": "GET", "target": "/", "status": 200}
    (tmp_path / "exchanges.jsonl").write_text("".join(json.dumps(call | row) + "\n" for row in rows))
    join = SuiteJoin.read(tmp_path / "marks.jsonl")
    head, count = join.write(tmp_path)
    assert head.tests == ["a", "b", "c"]
    assert (count, head.unowned, join.unanswered) == (3, 3, 1)
    assert [call.test for call in SuiteRecording.load(tmp_path / "suite.jsonl").calls] == ["b", "a", "c"]


def test_join_checks_for_overlap_within_each_worker() -> None:
    with pytest.raises(ValueError, match="overlap"):
        SuiteJoin(
            [Mark("a", 0, 10, "passed", "gw0"), Mark("b", 1, 2, "passed", "gw1"), Mark("c", 3, 5, "passed", "gw0")]
        )


class _Api(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


def test_printed_command_routes_xdist_before_conftest_import_and_excludes_controller(tmp_path: Path) -> None:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text("""
import os
from urllib.request import urlopen
import pytest

URL = os.environ["SERVICE_URL"]

def pytest_sessionstart(session):
    with urlopen(URL + "/session") as response:
        assert response.status == 204

@pytest.fixture
def api():
    return URL
""")
    (suite / "test_api.py").write_text("""
import os
from urllib.request import urlopen
import pytest

URL = os.environ["SERVICE_URL"]

@pytest.mark.parametrize("item", range(16))
def test_item(api, item):
    assert URL == api
    with urlopen(URL + "/" + str(item)) as response:
        assert response.status == 204
""")
    run = tmp_path / "with spaces"
    run.mkdir()
    (run / "marks.jsonl").write_text("old marks\n")
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            upstream = Address("127.0.0.1", server.server_port)
            with Watch(Address("127.0.0.1", 0), upstream, run, workers=4, url_env="SERVICE_URL") as watch:
                command = shlex.split(watch.installed_pytest)
                environment = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
                environment.pop("PYTEST_XDIST_WORKER", None)
                subprocess.run([sys.executable, *command[1:]], cwd=suite, env=environment, timeout=30, check=True)
        finally:
            server.shutdown()
            thread.join()
    join = SuiteJoin.read(run / "marks.jsonl")
    assert len(join.marks) == 16
    assert {mark.worker for mark in join.marks} == {"gw0", "gw1", "gw2", "gw3"}
    recording = join.run_folder(run)
    assert recording.unowned == 5
    assert len(recording.calls) == 16
    for call in recording.calls:
        assert call.test == f"test_api.py::test_item[{call.target[1:]}]"
    rows = [json.loads(line) for line in (run / "exchanges.jsonl").read_text().splitlines()]
    assert len({row["port"] for row in rows}) == 5
    assert len({(row["port"], row.get("worker")) for row in rows}) == 5


def test_missing_worker_response_names_its_port(tmp_path: Path, refused_port: int) -> None:
    with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", refused_port), tmp_path, workers=1) as watch:
        url = watch.urls[1]
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url)
    row = json.loads((tmp_path / "exchanges.jsonl").read_text())
    assert "error" in row
    assert row["worker"] == "gw0"
    assert url.endswith(f":{row['port']}")


@pytest.mark.parametrize("count", ["0", "-1", "65535"])
def test_worker_count_must_fit_the_available_ports(tmp_path: Path, count: str) -> None:
    with pytest.raises(SystemExit):
        cli.main(["watch", "--listen", "0", "--upstream", "1", "--workers", count, "--out", str(tmp_path)])
    assert not (tmp_path / "exchanges.jsonl").exists()


@pytest.mark.parametrize("runner", ["jest", "vitest"])
def test_worker_command_and_marks_for_node(
    tmp_path: Path, runner: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def serve(watch, ready):
        with watch:
            ready()

    monkeypatch.setattr(Watch, "serve", serve)
    cli.main(
        [
            "watch",
            "--runner",
            runner,
            "--listen",
            "0",
            "--upstream",
            "1",
            "--workers",
            "2",
            "--url-env",
            "PETS_URL",
            "--out",
            str(tmp_path),
        ]
    )
    command = shlex.split(capsys.readouterr().out.splitlines()[-1])
    urls = command[command.index("--urls") + 1].split(",")
    assert len(set(urls)) == 3
    assert command[command.index("--url-env") + 1] == "PETS_URL"
    if not shutil.which("node"):
        pytest.skip("Node is not installed")
    worker = "JEST_WORKER_ID" if runner == "jest" else "VITEST_POOL_ID"
    environment = dict(
        os.environ,
        LESSTESTS_RUNNER=runner,
        LESSTESTS_MARKS=str(tmp_path / "marks.jsonl"),
        LESSTESTS_URLS=",".join(urls),
        LESSTESTS_URL_ENV="PETS_URL",
        **{worker: "2"},
    )
    script = """
const Marks = require(process.argv[1]);
const marks = new Marks();
if (process.env.PETS_URL !== process.argv[2]) throw Error("wrong proxy");
marks.select("test", "a.js", ["name"]);
marks.start("test");
marks.end("test", "passed");
marks.write();
"""
    subprocess.run(["node", "-e", script, Watch.plugin_folder() / "marks.cjs", urls[2]], env=environment, check=True)
    assert SuiteJoin.read(tmp_path / "marks.jsonl").marks[0].worker == "gw1"


def test_repeated_recording_outside_the_project_keeps_pytest_ids(tmp_path: Path) -> None:
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "test_api.py").write_text("def test_api(): pass\n")
    output = tmp_path / "run"
    output.mkdir()
    marks = output / "marks.jsonl"
    marks.touch()
    with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", 1), output) as watch:
        command = shlex.split(watch.installed_pytest)
        subprocess.run([sys.executable, *command[1:]], cwd=suite, check=True)
    assert SuiteJoin.read(marks).marks[0].test == "test_api.py::test_api"


@pytest.mark.parametrize(
    ("urls", "dist"),
    [("main,one", "load"), ("main,one,one", "load"), ("main,one,two", "each")],
)
def test_incompatible_xdist_options_preserve_existing_marks(tmp_path: Path, urls: str, dist: str) -> None:
    marks = tmp_path / "marks.jsonl"
    marks.write_text("before\n")
    (tmp_path / "test_api.py").write_text("def test_api(): pass\n")
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "xdist",
        "-n",
        "2",
        "--dist",
        dist,
        "-p",
        "lesstests_marks",
        "--lesstests-marks",
        str(marks),
        "--lesstests-urls",
        urls,
    ]
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONPATH=str(Watch.plugin_folder()))
    env.pop("PYTEST_XDIST_WORKER", None)
    result = subprocess.run(command, cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "xdist" in result.stderr
    assert marks.read_text() == "before\n"


def test_delayed_worker_answers_use_request_time_when_available(tmp_path: Path) -> None:
    join = SuiteJoin(
        [
            Mark("sender", 0, 5, "passed", "gw0"),
            Mark("other worker", 1, 15, "passed", "gw1"),
            Mark("next", 6, 15, "passed", "gw0"),
        ]
    )
    exchanges = tmp_path / "exchanges.jsonl"
    row = {"worker": "gw0", "ns": 10, "sent_ns": 3, "method": "GET", "target": "/", "status": 200}
    error = {"worker": "gw0", "ns": 11, "sent_ns": 3, "error": "broken pipe", "answered": True}
    exchanges.write_text(json.dumps(row) + "\n" + json.dumps(error) + "\n")
    assert [call.test for call in join.recording(exchanges).calls] == ["sender"]
    assert join.unanswered == 0


@pytest.mark.parametrize("runner", ["mocha", "playwright", "junit", "testng"])
def test_workers_require_a_runner_with_worker_urls(
    tmp_path: Path, runner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite.jvm import Listener

    monkeypatch.setattr(Listener, "build", lambda *args: pytest.fail("Started the listener"))
    monkeypatch.setattr(Watch, "serve", lambda *args: pytest.fail("Started the proxy"))
    with pytest.raises(SystemExit, match="--workers.*pytest.*jest.*vitest"):
        cli.main(
            ["watch", "--listen", "0", "--upstream", "1", "--workers", "2", "--runner", runner, "--out", str(tmp_path)]
        )
    assert not (tmp_path / "exchanges.jsonl").exists()


def test_parallel_join_uses_the_sending_worker_and_time_for_a_delayed_reply(tmp_path: Path) -> None:
    join = SuiteJoin(
        [
            Mark("first", 10, 20, "passed", "gw0"),
            Mark("second", 22, 30, "passed", "gw0"),
            Mark("other", 10, 30, "passed", "gw1"),
        ]
    )
    sent = {"worker": "gw0", "ns": 25, "sent_ns": 15}
    rows = [sent | {"method": "GET", "target": "/", "status": 200}, sent | {"error": "closed", "answered": True}]
    path = tmp_path / "exchanges.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert [call.test for call in join.recording(path).calls] == ["first"]
    assert join.unanswered == 0


@pytest.mark.parametrize("second_start", [1, 4])
def test_one_id_cannot_be_joined_across_workers(second_start: int) -> None:
    with pytest.raises(ValueError, match="different workers"):
        SuiteJoin([Mark("a", 0, 3, "failed", "gw0"), Mark("a", second_start, 5, "passed", "gw1")])


def test_xdist_distinguishes_a_lost_worker_from_a_failing_test(tmp_path: Path) -> None:
    marks = tmp_path / "marks.jsonl"
    suite = tmp_path / "test_api.py"
    args = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "xdist",
        "-n",
        "1",
        "--max-worker-restart=0",
        "-p",
        "lesstests_marks",
        "--lesstests-marks",
        str(marks),
        "--lesstests-urls",
        "main,one",
    ]
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONPATH=str(Watch.plugin_folder()))
    env.pop("PYTEST_XDIST_WORKER", None)
    for crashed in (False, True):
        action = "os._exit(7)" if crashed else "assert False"
        suite.write_text(f"import os\ndef test_one(): pass\ndef test_two(): {action}\n")
        result = subprocess.run(args, cwd=tmp_path, env=env, capture_output=True, timeout=30, check=False)
        assert result.returncode == 1
        if crashed:
            assert len(marks.read_text().splitlines()) == 1
            with pytest.raises(ValueError, match="interrupted"):
                SuiteJoin.read(marks)
        else:
            assert [mark.outcome for mark in SuiteJoin.read(marks).marks] == ["passed", "failed"]
            marks.write_bytes(marks.read_bytes().splitlines(keepends=True)[0])
            with pytest.raises(ValueError, match="marks.jsonl"):
                SuiteJoin.read(marks)

    suite.write_text("def test_one(): pass\ndef test_two(): assert False\ndef test_three(): pass\n")
    result = subprocess.run([*args, "-x"], cwd=tmp_path, env=env, capture_output=True, timeout=30, check=False)
    assert result.returncode in (1, 2)
    with pytest.raises(ValueError, match="interrupted"):
        SuiteJoin.read(marks)


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_worker_and_controller_ignore_the_attempt_pytest_retries(
    tmp_path: Path, phase: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    marks = tmp_path / "marks.jsonl"
    controller = WorkerLog(marks)
    worker = MarkWriter(str(marks), "gw0")
    name = "test_one"
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    path = tmp_path / "test_api.py"
    path.write_text("def test_one(): pass")
    config = SimpleNamespace(rootpath=tmp_path, pluginmanager=None)
    worker.pytest_collection_finish(SimpleNamespace(items=[SimpleNamespace(nodeid=name, path=path, config=config)]))
    for retry in (True, False):
        controller.pytest_runtest_logstart(name)
        worker.pytest_runtest_logstart(name)
        for when in ("setup", "call", "teardown"):
            outcome = "rerun" if retry and when == phase else "passed"
            report = SimpleNamespace(
                nodeid=name, outcome=outcome, when=when, failed=False, skipped=False, passed=outcome == "passed"
            )
            controller.pytest_runtest_logreport(report)
            worker.pytest_runtest_logreport(report)
            if outcome == "rerun":
                break
        worker.pytest_runtest_logfinish(name)
        controller.pytest_runtest_logfinish(name)
    worker.pytest_unconfigure()
    controller.pytest_sessionfinish(0, SimpleNamespace(testscollected=1))
    recorded = SuiteJoin.read(marks).marks
    assert [(mark.test, mark.outcome) for mark in recorded] == [(name, "passed")]
    assert recorded[0].source is None


class _Item:
    """A test as pytest before 9.2 keeps it, with the id in `_nodeid`."""

    def __init__(self, name: str, path: Path, group: str, *, grouped: bool = True) -> None:
        options = SimpleNamespace(loadgroup=grouped)
        self.config = SimpleNamespace(
            rootpath=path.parent, pluginmanager=None, getoption=lambda key, default: getattr(options, key, default)
        )
        self.name, self.path, self.parent = name, path, SimpleNamespace(nodeid="a@b/test_api.py")
        self._nodeid = f"{self.parent.nodeid}::{name}{group}"

    @property
    def nodeid(self) -> str:
        return self._nodeid

    def __hash__(self) -> int:
        return hash(self._nodeid)


def test_groups_of_older_xdist_stay_out_of_the_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Before 3.9 xdist adds the group to the id on the worker, and pytest cannot select that id."""
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    path = tmp_path / "test_api.py"
    path.write_text("def test_one(): pass")
    items = [
        _Item("test_one", path, "@shop"),
        _Item("test_mail[a@b]", path, "@shop"),
        _Item("test_free[a@b]", path, ""),
    ]
    session = SimpleNamespace(items=items)
    writer = MarkWriter(str(tmp_path / "marks.jsonl"), "gw0")
    writer.pytest_collection_finish(session)
    for item in items:
        writer.pytest_runtest_logstart(item.nodeid)
        for when in ("setup", "call", "teardown"):
            report = SimpleNamespace(
                nodeid=item.nodeid, outcome="passed", when=when, failed=False, skipped=False, passed=True
            )
            writer.pytest_runtest_logreport(report)
        writer.pytest_runtest_logfinish(item.nodeid)
    rows = [json.loads(line) for line in (tmp_path / "marks.jsonl").read_text().splitlines()]
    assert [row["test"] for row in rows] == [f"a@b/test_api.py::test_{x}" for x in ("one", "mail[a@b]", "free[a@b]")]
    assert all(row["source"] for row in rows)


def _worker(kind: str, path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, SimpleNamespace]:
    config = SimpleNamespace(workerinput={}, workeroutput={})
    if kind == "marks":
        return MarkWriter(str(path), "gw0"), config
    # A simulated worker shares the interpreter and must not install global import hooks.
    monkeypatch.setattr("lesstests.suite.plugin.lesstests_inprocess.ClientImport", lambda config, clients: None)
    return Recorder(config, path), config


@pytest.mark.parametrize("kind", ["marks", "direct"])
def test_a_project_still_finds_what_it_noted_per_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """Pytest hashes an item by its id, so a changed id hides the item in a dict of the project."""
    recorder, _ = _worker(kind, tmp_path / "out.jsonl", monkeypatch)
    items = [_Item("test_one", tmp_path / "test_api.py", "@shop")]
    noted = {item: "audit" for item in items}

    class Loop:
        def pytest_runtestloop(self, session: SimpleNamespace) -> list[str | None]:
            return [noted.get(item) for item in session.items]

    manager = pytest.PytestPluginManager()
    # The loop of xdist runs before one recorder and after the other, so ask it on both sides.
    for plugin in (Loop(), recorder, Loop()):
        manager.register(plugin)
    session = SimpleNamespace(items=items)
    manager.hook.pytest_collection_finish(session=session)
    assert manager.hook.pytest_runtestloop(session=session) == ["audit"]
    assert noted[items[0]] == "audit"


def test_the_direct_recording_of_workers_has_no_groups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The controller sees only the ids with a group, so each worker tells it the plain ones."""
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    (tmp_path / "test_api.py").write_text("def test_one(): pass")
    output = tmp_path / "suite.jsonl"
    controller, config = _worker("direct", output, monkeypatch)
    del config.workerinput, config.workeroutput
    config.getoption = lambda name, default: "loadgroup"
    tests = {"test_one": "@shop", "test_mail[a@b]": "@a@b", "test_free[a@b]": ""}
    items = [_Item(name, tmp_path / "test_api.py", group) for name, group in tests.items()]
    finished = []
    for index, item in enumerate(items):
        worker, config = _worker("direct", output, monkeypatch)
        worker.pytest_collection_finish(SimpleNamespace(items=items))
        name = item.nodeid
        for outcome in ("rerun", "passed") if index == 0 else ("passed",):
            for side in (controller, worker):
                side.pytest_runtest_logstart(name)
            if finished:
                # A worker can end while a test still runs on another one.
                controller.pytest_testnodedown(finished.pop())
            for side in (controller, worker):
                for when in ("setup", "call", "teardown"):
                    side.pytest_runtest_logreport(
                        SimpleNamespace(
                            nodeid=name,
                            outcome=outcome,
                            when=when,
                            failed=False,
                            skipped=False,
                            passed=True,
                        )
                    )
            call = worker.start("GET", f"/{index}/{outcome}")
            call.status, call.complete = 200, True
            for side in (controller, worker):
                side.pytest_runtest_logfinish(name)
        worker.pytest_sessionfinish(SimpleNamespace(exitstatus=0))
        finished.append(SimpleNamespace(gateway=SimpleNamespace(id=str(index)), workeroutput=config.workeroutput))
    controller.pytest_testnodedown(finished.pop())
    controller.pytest_sessionfinish(SimpleNamespace(exitstatus=0, testscollected=3))
    head, *rows = map(json.loads, output.read_text().splitlines())
    plain = [f"a@b/test_api.py::{name}" for name in tests]
    assert (head["tests"], list(head["outcomes"]), list(head["sources"])) == (plain, plain, plain)
    assert head["retried"] == plain[:1]
    assert "complete" not in head
    assert [(row["test"], row["target"]) for row in rows] == [
        (name, f"/{index}/passed") for index, name in enumerate(plain)
    ]


def test_an_id_that_ends_like_a_group_stays_without_loadgroup(tmp_path: Path) -> None:
    path = tmp_path / "api.yaml"
    item = _Item("get user", path, "@shop", grouped=False)
    writer = MarkWriter(str(tmp_path / "marks.jsonl"), "gw0")
    writer.pytest_collection_finish(SimpleNamespace(items=[item]))
    writer.pytest_runtest_logstart(item.nodeid)
    writer.pytest_runtest_logreport(
        SimpleNamespace(nodeid=item.nodeid, outcome="passed", when="call", failed=False, skipped=False, passed=True)
    )
    writer.pytest_runtest_logfinish(item.nodeid)
    assert json.loads((tmp_path / "marks.jsonl").read_text())["test"] == "a@b/test_api.py::get user@shop"
