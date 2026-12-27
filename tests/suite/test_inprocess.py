import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from threading import Thread
from wsgiref.simple_server import make_server

import pytest
from request_owners import RequestOwners

from lesstests.record.proxy import Address
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.watch import SuiteJoin, Watch

# Only the transport contract is needed. The project's own environment supplies the real clients.
HTTPX = """
from types import SimpleNamespace

class AsyncByteStream:
    pass

class ASGITransport:
    async def handle_async_request(self, request):
        if request.method == 'FAIL':
            raise LookupError('no answer')
        body = b''.join([part async for part in request.stream])
        return SimpleNamespace(status_code=201, stream=SimpleNamespace(_body=[b'got ', body]))

class WSGITransport:
    def handle_request(self, request):
        return SimpleNamespace(status_code=202, stream=request.stream)

class SyncByteStream:
    pass
"""

SUITE = """
import asyncio
import pytest
import httpx
from types import SimpleNamespace

class Chunks(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'one'
        yield b'two'

def send(path, method='POST'):
    chunks = Chunks()
    url = SimpleNamespace(scheme='http', raw_path=path.encode())
    request = SimpleNamespace(method=method, url=url, stream=chunks)
    response = asyncio.run(httpx.ASGITransport().handle_async_request(request=request))
    assert request.stream is chunks
    assert response.stream._body == [b'got ', b'onetwo']

send('/unowned')

@pytest.fixture(scope='module')
def shared():
    send('/setup')
    yield
    send('/cleanup')

def test_a(shared):
    send('/%2F?a=b%20c')
    with pytest.raises(LookupError):
        send('/fail', 'FAIL')

def test_b(shared):
    send('/b')
"""


def _pytest(folder: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *args],
        cwd=folder,
        env={**os.environ, "PYTHONPATH": str(Watch.plugin_folder())},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("workers", [0, 2])
def test_direct_transport_keeps_test_owners_and_raw_chunks(tmp_path: Path, workers: int) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_api.py").write_text(SUITE)
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "run/suite.jsonl", "-n", str(workers))
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "run/suite.jsonl")
    head = json.loads((tmp_path / "run/suite.jsonl").read_text().splitlines()[0])
    assert head["request_count"] == len(suite.calls)
    first, last = "test_api.py::test_a", "test_api.py::test_b"
    assert suite.outcomes == {first: "passed", last: "passed"}
    assert suite.unowned == (workers or 1)
    assert suite.unanswered == 1
    assert "1 unanswered" in result.stdout
    assert "docs/pytest.md#unread-flask-responses" not in result.stdout
    for test, targets in (
        (first, ["/setup", "/%2F?a=b%20c", "/cleanup"] if workers else ["/setup", "/%2F?a=b%20c"]),
        (last, ["/setup", "/b", "/cleanup"] if workers else ["/b", "/cleanup"]),
    ):
        expected = [Call(test, "POST", path, 201, b"onetwo", b"got onetwo") for path in targets]
        if test == first:
            expected.insert(2, Call(test, "FAIL", "/fail", None))
        assert suite.by_test[test] == expected


def test_starlette_streams_and_websockets_are_left_to_the_client(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    package = tmp_path / "starlette"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "testclient.py").write_text("""
import httpx
from types import SimpleNamespace
events = []
class Stream(httpx.SyncByteStream):
    def __iter__(self):
        events.append("first")
        yield b"abc"
        events.append("second")
        yield b"def"
    def close(self):
        events.append("close")

class _TestClientTransport:
    def handle_request(self, request):
        if request.url.scheme == "ws":
            raise RuntimeError("upgrade")
        if request.method == 'HEAD':
            return SimpleNamespace(status_code=200, stream=SimpleNamespace(_stream=b''))
        return SimpleNamespace(status_code=200, stream=Stream())
""")
    (tmp_path / "test_app.py").write_text("""
from types import SimpleNamespace
import pytest
import httpx
from starlette.testclient import _TestClientTransport, events

def test_stream():
    client = _TestClientTransport()
    req = SimpleNamespace(method="GET", url=SimpleNamespace(scheme="ws", raw_path=b"/ws"))
    with pytest.raises(RuntimeError, match="upgrade"):
        client.handle_request(req)
    req.url = SimpleNamespace(scheme="https", raw_path=b"/data")
    result = client.handle_request(req)
    assert not events
    assert isinstance(result.stream, httpx.SyncByteStream)
    assert next(iter(result.stream)) == b"abc"
    result.stream.close()
    assert events == ["first", "close"]
    req.method = 'HEAD'
    client.handle_request(req)
""")
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 streams not read to the end" in result.stdout
    assert "docs/pytest.md#unread-flask-responses" in result.stdout
    assert "0 unanswered" in result.stdout
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == [
        Call("test_app.py::test_stream", "GET", "/data", 200, b"", b"abc"),
        Call("test_app.py::test_stream", "HEAD", "/data", 200),
    ]


def test_django_handlers_keep_uploads_and_lazy_answers(tmp_path: Path) -> None:
    package = tmp_path / "django/test"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "client.py").write_text("""
from types import SimpleNamespace
from io import BytesIO

class FakePayload:
    def __init__(self):
        self.__content = BytesIO(b"upload")
        self.__content.seek(6)
    def read(self):
        assert self.__content.tell() == 6
        self.__content.seek(0)
        return self.__content.read()

class ClientHandler:
    def __call__(self, environ):
        return SimpleNamespace(status_code=200, streaming=False, content=environ["wsgi.input"].read())

class AsyncClientHandler:
    async def __call__(self, scope):
        async def chunks():
            yield b"first"
            yield b"second"
        return SimpleNamespace(status_code=201, streaming=True, is_async=True, streaming_content=chunks())
""")
    (tmp_path / "test_django.py").write_text("""
import asyncio
import pytest
from django.test.client import FakePayload,ClientHandler,AsyncClientHandler

@pytest.fixture()
def cleanup():
    yield
    raise ValueError("fixture failed")

def test_sync(cleanup):
    env = {"PATH_INFO": "/a b", "REQUEST_METHOD": "POST", "QUERY_STRING": "x=1", "wsgi.input": FakePayload()}
    assert ClientHandler()(env).content == b"upload"

def test_async():
    async def send():
        result = await AsyncClientHandler()({"path": "/stream", "query_string": b"a=b", "method": "GET"})
        assert [x async for x in result.streaming_content] == [b"first",b"second"]
    asyncio.run(send())

@pytest.mark.skip
def test_skipped(): pass
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 1 and "fixture failed" in result.stdout
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert suite.outcomes == {
        "test_django.py::test_sync": "failed",
        "test_django.py::test_async": "passed",
        "test_django.py::test_skipped": "skipped",
    }
    assert suite.calls == [
        Call("test_django.py::test_sync", "POST", "/a%20b?x=1", 200, b"upload", b"upload"),
        Call("test_django.py::test_async", "GET", "/stream?a=b", 201, b"", b"firstsecond"),
    ]


def test_a_view_error_that_the_django_client_raises_is_no_answer(tmp_path: Path) -> None:
    """Requirement: Django makes a 500 of a view's error, but its client raises the error and drops that answer."""
    package = tmp_path / "django/test"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "client.py").write_text("""
from types import SimpleNamespace

def answer():
    headers = {"Content-Encoding": "br"}
    return SimpleNamespace(status_code=500, streaming=False, content=b"Server Error", headers=headers)

class ClientHandler:
    def __call__(self, environ):
        return answer()

class AsyncClientHandler:
    async def __call__(self, scope):
        return answer()

class ClientMixin:
    def __init__(self, raises):
        self.raises = raises
    def check_exception(self, response):
        if self.raises:
            raise RuntimeError("from the view")

class Client(ClientMixin):
    def get(self, path):
        response = ClientHandler()({"PATH_INFO": path, "REQUEST_METHOD": "GET"})
        self.check_exception(response)
        return response

class AsyncClient(ClientMixin):
    async def get(self, path):
        response = await AsyncClientHandler()({"path": path, "method": "GET"})
        self.check_exception(response)
        return response
""")
    (tmp_path / "test_view.py").write_text("""
import asyncio
import pytest
from django.test.client import AsyncClient, Client

def test_raises():
    with pytest.raises(RuntimeError, match="from the view"):
        Client(True).get("/pets")

def test_async_raises():
    with pytest.raises(RuntimeError, match="from the view"):
        asyncio.run(AsyncClient(True).get("/pets"))

def test_answer():
    assert Client(False).get("/pets").content == b"Server Error"
""")
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 requests, 0 outside tests, 2 unanswered, 0 streams not read to the end" in result.stdout
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == [
        Call("test_view.py::test_raises", "GET", "/pets", None),
        Call("test_view.py::test_async_raises", "GET", "/pets", None),
        Call("test_view.py::test_answer", "GET", "/pets", 500, b"", b"Server Error", codings=("", "br")),
    ]


def test_httpx_wsgi_keeps_the_owner_when_the_next_test_reads_the_answer(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_wsgi.py").write_text("""
import httpx
from types import SimpleNamespace

class Stream:
    def __iter__(self):
        yield b"hello"
        yield b"there"
    def close(self):
        self.closed = True

stream = Stream()
def test_start():
    global response
    url = SimpleNamespace(raw_path=b"/a", scheme="https")
    req = SimpleNamespace(method="POST", url=url, _content=b"data", stream=stream)
    response = httpx.WSGITransport().handle_request(req)

def test_read():
    assert list(response.stream) == [b"hello", b"there"]
    response.stream.close()
    assert stream.closed
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == [
        Call("test_wsgi.py::test_start", "POST", "/a", 202, b"data", b"hellothere")
    ]


def test_fixture_owners_and_bodies_match_the_same_wsgi_app_through_watch(tmp_path: Path) -> None:
    package = tmp_path / "werkzeug"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "test.py").write_text("""
class Client:
    def __init__(self, app):
        self.app = app
    def run_wsgi_app(self, environ, buffered=False):
        status = []
        chunks = self.app(environ, lambda code, headers: status.append(code))
        return list(chunks) if buffered else iter(chunks), status[0], []
""")
    (tmp_path / "app.py").write_text("""
def app(env, start):
    answer = b"ok:" + env["wsgi.input"].read(int(env["CONTENT_LENGTH"]))
    start("201 Created", [("Content-Length", str(len(answer)))])
    return [answer[:2], answer[2:]]
""")
    (tmp_path / "test_wsgi.py").write_text("""
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
import pytest
from app import app
from werkzeug.test import Client

def send(path):
    body = path.encode()
    if Path("port").exists():
        with urlopen("http://127.0.0.1:" + Path("port").read_text() + path + "?x=1", data=body) as result:
            answer = result.read()
    else:
        env = {"RAW_URI": path.lstrip("/") + "?x=1", "REQUEST_METHOD": "POST", "QUERY_STRING": "x=1",
               "wsgi.input": BytesIO(body), "CONTENT_LENGTH": str(len(body))}
        result, status, _ = Client(app).run_wsgi_app(env, buffered=path == "/setup")
        assert status == "201 Created"
        answer = b"".join(result)
    assert answer == b"ok:" + body

@pytest.fixture(scope="module", autouse=True)
def shared():
    send("/setup")
    yield
    send("/cleanup")

@pytest.fixture(autouse=True)
def each():
    send("/before")
    yield
    send("/after")

def test_first(): send("/first")
def test_last(): send("/last")
""")
    namespace = runpy.run_path(str(tmp_path / "app.py"))
    port = tmp_path / "port"
    with make_server("127.0.0.1", 0, namespace["app"]) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", server.server_port), tmp_path) as proxy:
                port.write_text(str(proxy.port))
                watched = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-marks", "marks.jsonl")
                assert watched.returncode == 0, watched.stdout + watched.stderr
        finally:
            server.shutdown()
            thread.join()
    port.unlink()
    direct = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "direct.jsonl")
    assert direct.returncode == 0, direct.stdout + direct.stderr
    joined = SuiteJoin.read(tmp_path / "marks.jsonl").run_folder(tmp_path)
    assert joined.requests == {"test_wsgi.py::test_first": 4, "test_wsgi.py::test_last": 4}
    assert SuiteRecording.load(tmp_path / "direct.jsonl") == joined


def test_output_conflict_is_a_usage_error_before_truncation(tmp_path: Path) -> None:
    path = tmp_path / "suite.jsonl"
    path.write_text("existing")
    result = _pytest(
        tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", str(path), "--lesstests-marks", "./suite.jsonl"
    )
    assert result.returncode == 4 and "different files" in result.stderr
    assert path.read_text() == "existing"


def _direct(folder: Path, source: str, *args: str) -> subprocess.CompletedProcess[str]:
    (folder / "httpx.py").write_text(HTTPX)
    (folder / "test_api.py").write_text(SUITE.partition("send('/unowned')")[0] + source)
    return _pytest(folder, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl", *args)


def test_lost_worker_invalidates_the_whole_recording(tmp_path: Path) -> None:
    result = _direct(
        tmp_path,
        """
import os
def test_passes(): send("/first")
def test_crashes(): os._exit(17)
""",
        "-n",
        "1",
        "--max-worker-restart=0",
    )
    assert result.returncode != 0
    assert "1 passed" in result.stdout
    assert "no recording" in result.stdout + result.stderr and "gw0" in result.stdout + result.stderr
    with pytest.raises(ValueError, match="no head"):
        SuiteRecording.load(tmp_path / "suite.jsonl")


def test_interruption_matches_finished_marks_only(tmp_path: Path) -> None:
    result = _direct(
        tmp_path,
        """
def test_passes(): send("/first")
def test_interrupted():
    send("/interrupted")
    raise KeyboardInterrupt
""",
        "--lesstests-marks",
        "marks.jsonl",
    )
    assert result.returncode == 2, result.stdout + result.stderr
    with pytest.raises(ValueError, match="interrupted"):
        SuiteJoin.read(tmp_path / "marks.jsonl")
    # Check the completed rows separately, as in an older log without a status.
    (tmp_path / "finished.jsonl").write_bytes((tmp_path / "marks.jsonl").read_bytes())
    marks = SuiteJoin.read(tmp_path / "finished.jsonl").marks
    assert [mark.test for mark in marks] == ["test_api.py::test_passes"]
    path = tmp_path / "suite.jsonl"
    head, *calls = map(json.loads, path.read_text().splitlines())
    assert head["outcomes"] == {mark.test: mark.outcome for mark in marks}
    assert [call["target"] for call in calls] == ["/first"]
    assert head["unowned"] == 1
    assert head["complete"] is False
    with pytest.raises(ValueError, match="incomplete"):
        SuiteRecording.load(path)


def test_overlapping_calls_and_a_thread_that_outlives_its_test(tmp_path: Path) -> None:
    result = _direct(
        tmp_path,
        """
from threading import Barrier, Event, Thread
from concurrent.futures import ThreadPoolExecutor
barrier = Barrier(2, timeout=10)
resume = Event()
class Concurrent(Chunks):
    async def __aiter__(self):
        barrier.wait()
        async for part in super().__aiter__():
            yield part
def call(path):
    stream = Concurrent()
    req = SimpleNamespace(method="POST",url=SimpleNamespace(raw_path=path),stream=stream)
    asyncio.run(httpx.ASGITransport().handle_async_request(req))
def late():
    if resume.wait(10):
        send("/late")
thread = Thread(target=late)
def test_a():
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(call, [b"/left", b"/right"]))
    thread.start()
def test_b():
    resume.set()
    thread.join(10)
    assert not thread.is_alive()
""",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert sorted(call.target for call in suite.by_test["test_api.py::test_a"]) == ["/left", "/right"]
    assert [call.target for call in suite.by_test["test_api.py::test_b"]] == ["/late"]


def test_plain_pytest_does_not_import_or_patch_clients(tmp_path: Path) -> None:
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_plain.py").write_text("""
import sys
def test_untouched():
    assert "lesstests_inprocess" not in sys.modules
    assert "httpx" not in sys.modules
    import httpx
    assert not hasattr(httpx.ASGITransport.handle_async_request, "__wrapped__")
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not list(tmp_path.glob("*.jsonl"))


def test_a_protocol_without_a_result_never_passes(tmp_path: Path) -> None:
    (tmp_path / "conftest.py").write_text("""
def pytest_runtest_protocol(item):
    hooks = item.ihook
    hooks.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
    hooks.pytest_runtest_logfinish(nodeid=item.nodeid, location=item.location)
    return True
""")
    result = _direct(tmp_path, "def test_skipped_by_runner(): pass", "--lesstests-marks", "marks.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not SuiteJoin.read(tmp_path / "marks.jsonl").marks
    assert not SuiteRecording.load(tmp_path / "suite.jsonl").outcomes


def test_abrupt_exit_cannot_leave_an_old_recording(tmp_path: Path) -> None:
    recording = tmp_path / "suite.jsonl"
    recording.write_text('{"tests": [], "outcomes": {}}\n')
    result = _direct(tmp_path, "import os\ndef test_exit(): os._exit(17)")
    assert result.returncode == 17
    assert not recording.read_bytes()


def test_stop_after_failure_retains_the_completed_failed_test(tmp_path: Path) -> None:
    result = _direct(tmp_path, 'def test_red():\n    send("/red")\n    assert False\ndef test_after(): pass', "-x")
    assert result.returncode == 1
    path = tmp_path / "suite.jsonl"
    head, *calls = map(json.loads, path.read_text().splitlines())
    assert head["outcomes"] == {"test_api.py::test_red": "failed"}
    assert [call["target"] for call in calls] == ["/red"]
    with pytest.raises(ValueError, match="incomplete"):
        SuiteRecording.load(path)


@pytest.mark.parametrize("cut", [True, False])
def test_maxfail_only_invalidates_a_run_that_left_tests_out(tmp_path: Path, cut: bool) -> None:
    from lesstests import cli
    from lesstests.suite.daily import DailyPick

    source = 'def test_one(): send("/one")\ndef test_red(): assert False\n'
    if cut:
        source += "def test_later(): pass\n"
    result = _direct(tmp_path, source, "--maxfail=1", "--lesstests-marks", "marks.jsonl")
    assert result.returncode == 1
    layout = tmp_path / "suite.jsonl"
    marks = tmp_path / "marks.jsonl"
    pick = tmp_path / "pick"
    if cut:
        with pytest.raises(ValueError, match="interrupted"):
            SuiteJoin.read(marks)
        with pytest.raises(ValueError, match="incomplete"):
            DailyPick(tmp_path, ["test_api.py::test_one"])
        with pytest.raises(SystemExit):
            cli.main(["reduce", "--recording", str(layout), "--out", str(pick)])
        assert not pick.exists()
    else:
        assert len(SuiteJoin.read(marks).marks) == 2
        cli.main(["reduce", "--recording", str(layout), "--out", str(pick)])
        assert (pick / "cover.txt").read_text().splitlines() == ["test_api.py::test_one"]


def test_xdist_each_cannot_combine_a_pass_and_a_failure_into_one_test(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("def test_api(worker_id): assert worker_id == 'gw0'\n")
    output = tmp_path / "suite.jsonl"
    output.write_text("before")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process=suite.jsonl", "-n2", "--dist=each")
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert "--dist=each" in result.stderr
    assert output.read_text() == "before"


def test_xdist_duplicate_from_collection_invalidates_the_recording(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("def test_api(worker_id): assert worker_id == 'gw0'\n")
    (tmp_path / "conftest.py").write_text("def pytest_collection_modifyitems(items): items.extend(items[:])\n")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process=suite.jsonl", "-n2")
    assert "1 failed, 1 passed" in result.stdout
    assert "test_api.py::test_api" in result.stdout + result.stderr
    assert "multiple workers" in result.stdout + result.stderr
    assert (tmp_path / "suite.jsonl").read_bytes() == b""


def test_a_serial_retry_keeps_the_last_outcome(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("attempts = iter([False, True])\ndef test_api(): assert next(attempts)\n")
    (tmp_path / "conftest.py").write_text("def pytest_collection_modifyitems(items): items.extend(items[:])\n")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process=suite.jsonl")
    assert "1 failed, 1 passed" in result.stdout
    assert SuiteRecording.load(tmp_path / "suite.jsonl").outcomes == {"test_api.py::test_api": "passed"}


def test_overlapping_attempts_on_one_worker_leave_no_result(tmp_path: Path) -> None:
    (tmp_path / "test_api.py").write_text("def test_api(): pass\n")
    (tmp_path / "conftest.py").write_text("""
def pytest_runtest_setup(item):
    item.ihook.pytest_runtest_logstart(nodeid=item.nodeid, location=item.location)
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process=suite.jsonl")
    assert result.returncode == pytest.ExitCode.TESTS_FAILED
    assert "overlapped" in result.stdout + result.stderr
    assert (tmp_path / "suite.jsonl").read_bytes() == b""


def test_webtest_follows_redirects_once_and_leaves_other_wsgi_calls_alone(tmp_path: Path) -> None:
    for name in ("webtest", "werkzeug"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").touch()
    (tmp_path / "werkzeug/test.py").write_text("""
class Client:
    def run_wsgi_app(self, environ, buffered=False):
        return [b"answer"], "200 OK", []
""")
    (tmp_path / "webtest/app.py").write_text("""
from types import SimpleNamespace
from werkzeug.test import Client

class TestApp:
    __test__ = False
    def do_request(self, req, status=None, expect_errors=None):
        env = req.environ
        if env["PATH_INFO"] == "/error":
            raise RuntimeError("no response")
        if env["PATH_INFO"] == "/start":
            assert env["wsgi.input"].read() == b"posted"
            follow = lambda: self.do_request(SimpleNamespace(environ={
                "SCRIPT_NAME": "/api", "PATH_INFO": "/api/end", "QUERY_STRING": "key=a%20b"
            }))
            return SimpleNamespace(status_int=302, body=b"redirect", follow=follow)
        # A WSGI adapter can pass this very request on to a second supported client.
        env["PATH_INFO"] = env["PATH_INFO"].removeprefix(env["SCRIPT_NAME"])
        env["paste.testing_variables"] = {}
        Client().run_wsgi_app(dict(env))
        Client().run_wsgi_app(dict(env, PATH_INFO="/other"))
        return SimpleNamespace(status_int=200, body=b"done", request=req)
""")
    (tmp_path / "test_app.py").write_text("""
from io import BytesIO
from types import SimpleNamespace
import pytest
from webtest.app import TestApp
from werkzeug.test import Client

class App(TestApp):
    pass

def test_post():
    app = App()
    env = {"REQUEST_METHOD": "POST", "PATH_INFO": "/start", "wsgi.input": BytesIO(b"posted")}
    redirect = app.do_request(req=SimpleNamespace(environ=env), status=302)
    assert redirect.body == b"redirect"
    with pytest.raises(RuntimeError):
        app.do_request(SimpleNamespace(environ={"PATH_INFO": "/error"}))
    response = redirect.follow()
    assert response.body == b"done"
    Client().run_wsgi_app(response.request.environ)
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    test = "test_app.py::test_post"
    assert suite.calls == [
        Call(test, "POST", "/start", 302, b"posted", b"redirect"),
        Call(test, "GET", "/error", None),
        Call(test, "GET", "/api/end?key=a%20b", 200, b"", b"done"),
        Call(test, "GET", "/api/other?key=a%20b", 200, b"", b"answer"),
        Call(test, "GET", "/api/end?key=a%20b", 200, b"", b"answer"),
    ]
    assert "1 unanswered" in result.stdout


def test_direct_daily_matches_join_and_detects_stale_inputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests import cli
    from lesstests.suite.daily import DailyPick

    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    (tmp_path / "httpx.py").write_text(HTTPX)
    source = tmp_path / "test_api.py"
    source.write_text(
        SUITE.split("send('/unowned')")[0]
        + """
def test_a(): send('/a')
def test_copy(): send('/a')
def test_idle(): pass
"""
    )
    direct, joined = tmp_path / "direct", tmp_path / "joined"
    run = _pytest(
        tmp_path,
        "-p",
        "lesstests_marks",
        "--lesstests-marks",
        "joined/marks.jsonl",
        "--lesstests-in-process",
        "direct/suite.jsonl",
    )
    assert run.returncode == 0, run.stdout + run.stderr
    layout = direct / "suite.jsonl"
    suite = SuiteRecording.load(layout)
    marks = SuiteJoin.read(joined / "marks.jsonl").marks
    times = {mark.test: mark.start_ns for mark in marks}
    with (joined / "exchanges.jsonl").open("w") as file:
        for call in suite.calls:
            row = call.to_dict()
            row["ns"] = times[row.pop("test")]
            print(json.dumps(row), file=file)
    cli.main(["join", "--run", str(joined)])
    assert SuiteRecording.load(joined / "suite.jsonl") == suite
    source.write_text(source.read_text() + "\n")
    for folder in (direct, joined):
        cli.main(["reduce", "--recording", str(folder / "suite.jsonl"), "--out", str(folder / "pick")])
    kept = (direct / "pick/cover.txt").read_text().splitlines()
    plan = DailyPick(direct, kept)
    proxy = DailyPick(joined, kept)
    assert plan.sources == proxy.sources
    assert abs(plan.recorded - proxy.recorded) <= 1
    assert plan.dropped == proxy.dropped == {next(t for t in suite.tests[:2] if t not in kept): kept}
    plan.save(direct / "daily.json")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-daily", "direct/daily.json")
    assert result.returncode == 0, result.stderr
    assert "3 ran, 0 left out" in result.stdout
    for path in (layout, direct / "pick/reduction.json", joined / "marks.jsonl", joined / "exchanges.jsonl"):
        original = path.read_bytes()
        folder = joined if path.parent == joined else direct
        path.unlink()
        with pytest.raises((ValueError, OSError)):
            DailyPick(folder, kept)
        path.write_bytes(original.replace(b"/a", b"/b") if path == layout else b"{}")
        with pytest.raises((ValueError, OSError)):
            DailyPick(folder, kept)
        path.write_bytes(original)


def test_direct_sources_require_opt_in_and_unique_test_ids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LESSTESTS_SOURCES", raising=False)
    (tmp_path / "test_api.py").write_text("def test_one(): pass\ndef test_two(): pass\n")
    (tmp_path / "conftest.py").write_text("def pytest_collection_modifyitems(items): items.append(items[0])\n")
    layout = tmp_path / "suite.jsonl"
    args = ("-p", "lesstests_marks", "--lesstests-in-process", str(layout))
    assert _pytest(tmp_path, *args).returncode == 0
    ordinary = json.loads(layout.read_text())
    from lesstests.suite.daily import DailyPick

    with pytest.raises(ValueError, match="LESSTESTS_SOURCES=1"):
        DailyPick(tmp_path, ["test_api.py::test_two"])
    assert "sources" not in ordinary and "recorded" not in ordinary
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    assert _pytest(tmp_path, *args).returncode == 0
    head = json.loads(layout.read_text())
    assert head.pop("recorded") > 0
    sources = head.pop("sources")
    assert sources["test_api.py::test_one"] is None
    assert len(sources["test_api.py::test_two"]) == 64
    assert head == ordinary


@pytest.mark.parametrize("workers", [0, 2])
def test_direct_only_export_binds_the_original_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: int
) -> None:
    from lesstests import cli
    from lesstests.suite.daily import DailyPick

    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_api.py").write_text(
        SUITE.split("send('/unowned')")[0] + "def test_a(): send('/a')\ndef test_copy(): send('/a')\n"
    )
    args = ("-p", "lesstests_marks")
    record = _pytest(tmp_path, *args, "--lesstests-in-process", "run/suite.jsonl", "-n", str(workers))
    assert record.returncode == 0
    run = tmp_path / "run"
    layout = run / "suite.jsonl"
    pick = run / "pick"
    cli.main(["reduce", "--recording", str(layout), "--out", str(pick)])
    plan = tmp_path / "daily.json"
    cli.main(["daily", "--run", str(run), "--kept", str(pick / "cover.txt"), "--out", str(plan)])
    if workers:
        refused = _pytest(tmp_path, *args, "--lesstests-daily", str(plan), "-n", str(workers))
        assert refused.returncode == pytest.ExitCode.USAGE_ERROR and "-n 0" in refused.stderr
    small = _pytest(tmp_path, *args, "--lesstests-daily", str(plan), "-n", "0")
    assert small.returncode == 0 and "1 ran, 1 left out" in small.stdout
    kept = (pick / "cover.txt").read_text().splitlines()
    marks = run / "marks.jsonl"
    marks.touch()
    with pytest.raises(ValueError, match="separate folder"):
        DailyPick(run, kept)
    marks.unlink()
    lines = layout.read_text().splitlines(keepends=True)
    head = json.loads(lines[0])
    head["sources"][kept[0]] = "a" * 64
    lines[0] = json.dumps(head) + "\n"
    layout.write_text("".join(lines))
    with pytest.raises(ValueError, match="stale"):
        DailyPick(run, kept)


def test_xdist_sources_require_agreement_even_after_a_retry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from lesstests.suite.plugin.lesstests_inprocess import Recorder

    # Simulated workers share the interpreter and must not install global import hooks.
    monkeypatch.setattr("lesstests.suite.plugin.lesstests_inprocess.ClientImport", lambda config, clients: None)
    controller = Recorder(SimpleNamespace(), tmp_path / "suite.jsonl")
    for index, digest in enumerate(["a", "b", "a"]):
        config = SimpleNamespace(workerinput={}, workeroutput={})
        worker = Recorder(config, controller.path)
        worker.sources = {"stable": "s" * 64, "changed": digest * 64, "retry": "r" * 64}
        if index == 1:
            worker.pytest_runtest_logstart("retry")
            worker.pytest_runtest_logfinish("retry")
            worker.pytest_runtest_logstart("retry")
            worker.pytest_runtest_logfinish("retry")
        worker.pytest_sessionfinish(SimpleNamespace(exitstatus=0))
        node = SimpleNamespace(gateway=SimpleNamespace(id=str(index)), workeroutput=config.workeroutput)
        controller.pytest_testnodedown(node)
    assert controller.sources == {"stable": "s" * 64, "changed": None, "retry": None}


def test_teardown_retry_cannot_supply_a_daily_omission(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests import cli
    from lesstests.suite.daily import DailyPick

    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_api.py").write_text(
        SUITE.split("send('/unowned')")[0]
        + """
paths = iter(['/first', '/again'])
def test_retry(): send(next(paths))
def test_same(): send('/again')
def test_copy(): send('/again')
"""
    )
    (tmp_path / "conftest.py").write_text("""
import pytest

def pytest_collection_modifyitems(items):
    items.insert(1, items[0])

@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if item.name == "test_retry" and call.when == "teardown" and not hasattr(item, "retried"):
        item.retried = True
        report.outcome = "rerun"
    return report
""")
    run = tmp_path / "run"
    layout = run / "suite.jsonl"
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", str(layout))
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(layout)
    assert suite.unowned == 1
    assert [call.target for call in suite.calls] == ["/again"] * 3
    retry, same, copy = suite.tests
    assert suite.retried == [retry]
    pick = run / "pick"
    keep = tmp_path / "keep.txt"
    keep.write_text(same + "\n")
    cli.main(["reduce", "--recording", str(layout), "--out", str(pick), "--keep", str(keep)])
    plan = DailyPick(run, [same])
    assert plan.sources[retry] is None
    assert plan.dropped == {copy: [same]}
    plan.save(run / "plan.json")
    if os.name == "posix":
        for path in (layout, run / "plan.json"):
            assert path.stat().st_mode & 0o077 == 0


def test_auto_uses_the_pytest_recording_once_and_checks_the_pick_without_the_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-q")
    monkeypatch.setenv("API_PORT", "untouched")
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    monkeypatch.setattr(Watch, "__init__", lambda *args: pytest.fail("opened a proxy"))
    Path("httpx.py").write_text(HTTPX)
    Path("test_api.py").write_text(SUITE)
    Path("conftest.py").write_text("""
import os
def pytest_sessionstart(session):
    with open("launches", "a") as f:
        print(os.environ["API_PORT"], "--lesstests-in-process" in os.environ["PYTEST_ADDOPTS"], file=f)
""")
    out = Path("my ' run")
    cli.main(
        [
            "auto",
            "--in-process",
            "--out",
            str(out),
            "--report",
            "--before",
            'echo "$API_PORT" >> resets',
            "--repair",
            "--",
            sys.executable,
            "-m",
            "pytest",
            "test_api.py",
        ]
    )
    assert not (out / "marks.jsonl").exists()

    # A request without an answer still counts.
    assert len(SuiteRecording.load(out / "suite.jsonl").calls) == 5
    assert (out / "pick/report.md").is_file()
    assert (out / "checked/repaired.txt").read_bytes() == (out / "pick/cover.txt").read_bytes()
    assert json.loads((out / "checked/repair.json").read_text())["final_runs"] == [[], []]
    assert Path("launches").read_text().splitlines() == ["untouched True", "untouched False", "untouched False"]
    assert Path("resets").read_text().splitlines() == ["untouched"] * 3
    plan = out / "plan.json"
    cli.main(["daily", "--run", str(out), "--kept", str(out / "checked/repaired.txt"), "--out", str(plan)])
    assert all(json.loads(plan.read_text())["sources"].values())


def test_repair_refuses_a_pick_beside_an_interrupted_recording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from lesstests import cli

    pick = tmp_path / "pick"
    pick.mkdir()
    for name in ("order.txt", "cover.txt"):
        (pick / name).write_text("test_api.py::test_passes\n")
    (tmp_path / "suite.jsonl").write_text('{"complete":false,"tests":[],"outcomes":{}}\n')
    with pytest.raises(SystemExit):
        cli.main(
            [
                "repair",
                "--order",
                str(pick / "order.txt"),
                "--kept",
                str(pick / "cover.txt"),
                "--out",
                str(tmp_path / "checked"),
                "--run",
                "false {tests} {report}",
            ]
        )
    assert "recording is incomplete" in capsys.readouterr().err
    assert not (tmp_path / "checked").exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--lesstests-marks", "marks", "--lesstests-daily", "missing.json"],
        ["--lesstests-marks", "marks", "--lesstests-urls", "http://localhost"],
        ["--lesstests-daily", "missing.json"],
        ["--lesstests-marks", "marks"],
        ["--lesstests-daily", "marks.status"],
    ],
)
def test_invalid_options_preserve_the_direct_recording(tmp_path: Path, arguments: list[str]) -> None:
    from lesstests.suite.daily_plan import DailyPlan

    path = tmp_path / "marks.status"
    original = DailyPlan.encode({"version": 1, "recorded": 1, "sources": {"a": None}, "dropped": {}})
    path.write_text(original)
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", str(path), *arguments)
    assert result.returncode == 4, result.stdout + result.stderr
    assert path.read_text() == original
    assert not (tmp_path / "marks").exists()


def test_repeated_id_owns_only_the_last_completed_attempt(tmp_path: Path) -> None:
    result = _direct(
        tmp_path,
        'paths = iter(["/first", "/second"])\ndef test_twice(): send(next(paths))',
        "--keep-duplicates",
        "--lesstests-marks",
        "marks.jsonl",
        "test_api.py",
        "test_api.py",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    join = SuiteJoin.read(tmp_path / "marks.jsonl")
    first, last = join.marks
    assert RequestOwners.at(join, tmp_path, first.start_ns, last.start_ns) == [None, last.test]
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert [(call.test, call.target) for call in suite.calls] == [(last.test, "/second")]
    assert suite.unowned == 1


def test_direct_recorder_refuses_a_multiline_test_id(tmp_path: Path) -> None:
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\ndisable_test_id_escaping_and_forfeit_all_rights_to_community_support = true\n"
    )
    result = _direct(tmp_path, '@pytest.mark.parametrize("item", ["a\\nb"])\ndef test_api(item): send("/api")')
    assert result.returncode != 0
    assert "one line" in result.stdout + result.stderr
    assert (tmp_path / "suite.jsonl").read_bytes() == b""


def test_repeated_id_does_not_keep_an_earlier_unanswered_request(tmp_path: Path) -> None:
    result = _direct(
        tmp_path,
        """
attempts = iter([1, 2])

def test_twice():
    if next(attempts) == 1:
        with pytest.raises(LookupError):
            send("/first", "FAIL")
    else:
        send("/second")
""",
        "--keep-duplicates",
        "test_api.py",
        "test_api.py",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert [call.target for call in suite.calls] == ["/second"]
    assert suite.unanswered == 1


def test_standalone_plugin_needs_nothing_newer_than_python_3_10(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A suite with its own environment can use an older Python than lesstests."""
    monkeypatch.setenv("LESSTESTS_SOURCES", "1")
    (tmp_path / "old.py").write_text("""
import datetime, hashlib, sys, warnings
import pytest

class OldWarnings(warnings.catch_warnings):
    def __init__(self, *, record=False, module=None):
        super().__init__(record=record, module=module)

sys.modules["tomllib"] = None
del hashlib.file_digest, datetime.UTC
warnings.catch_warnings = OldWarnings
import lesstests.suite.plugin.daily
""")
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_api.py").write_text(SUITE)
    result = _pytest(tmp_path, "-p", "old", "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    head = json.loads((tmp_path / "suite.jsonl").read_text().splitlines()[0])
    assert all(head["sources"].values())


def test_standalone_httpx_plugin_carries_coding_labels_without_headers(tmp_path: Path) -> None:
    fake = HTTPX.replace("status_code=201,", "status_code=201, headers={'Content-Encoding': 'BR'},")
    suite = SUITE.replace("method=method, url=url", "method=method, url=url, headers={'Content-Encoding':'deflate'}")
    (tmp_path / "httpx.py").write_text(fake)
    (tmp_path / "test_api.py").write_text(suite)
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "run/suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    suite_file = tmp_path / "run/suite.jsonl"
    calls = SuiteRecording.load(suite_file).calls
    assert calls and all(c.codings == ("deflate", "br" if c.status else "") for c in calls)
    assert "Content-Encoding" not in suite_file.read_text()


def test_workers_record_without_items_on_the_controller(tmp_path: Path) -> None:
    """Before pytest 8 only a session that collects tests itself has items."""
    (tmp_path / "httpx.py").write_text(HTTPX)
    (tmp_path / "test_api.py").write_text(SUITE)
    (tmp_path / "conftest.py").write_text("""
def pytest_sessionstart(session):
    if not hasattr(session.config, "workerinput"):
        del session.items
""")
    result = _pytest(tmp_path, "-p", "lesstests_marks", "--lesstests-in-process", "suite.jsonl", "-n", "2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert SuiteRecording.load(tmp_path / "suite.jsonl").outcomes.keys() == {
        "test_api.py::test_a",
        "test_api.py::test_b",
    }


@pytest.mark.parametrize("case", ["one", "two", "missing", "broken", "off"])
def test_app_description_only_from_one_observed_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], case: str
) -> None:
    from lesstests import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    Path("httpx.py").write_text(HTTPX)
    Path("test_api.py").write_text(f"""
from pathlib import Path
from types import SimpleNamespace
import httpx

class FastAPI:
    __module__ = "fastapi.applications"

    def openapi(self):
        with Path("called").open("a") as out:
            out.write("x")
        if {case == "broken"}:
            raise RuntimeError("private app failure")
        paths = {{"/pets/{{name}}":{{"get":{{}}}}}}
        if {case == "two"} and self is not app:
            paths["/pets/{{name}}"]["post"] = {{}}
        return {{"openapi":"3.1.0", "paths":paths}}

app = FastAPI()
def send(name, instance):
    transport = httpx.WSGITransport()
    transport.app = instance
    url = SimpleNamespace(scheme="http", raw_path=("/pets/" + name).encode())
    transport.handle_request(SimpleNamespace(method="GET", url=url, stream=SimpleNamespace(_stream=b"")))

def test_a():
    send("one", app if {case != "missing"} else object())

def test_b():
    send("two", FastAPI() if {case == "two"} else app if {case != "missing"} else object())
""")
    options = [] if case == "off" else ["--openapi", "app"]
    command = ["auto", "--in-process", "--out", "run", *options, "--", sys.executable, "-m", "pytest", "-q"]
    path = Path("run/openapi.json")
    if case in {"one", "off"}:
        cli.main(command)
        if case == "one":
            assert Path("called").read_text() == "x"
            assert path.stat().st_mode & 0o077 == 0
            assert len(Path("run/pick/cover.txt").read_text().splitlines()) == 1
            assert "run/openapi.json" in capfd.readouterr().out
            listed = (
                "test_api.py::test_b" if "test_a" in Path("run/pick/cover.txt").read_text() else "test_api.py::test_a"
            )
            Path("keep.txt").write_text(listed + "\n")
            cli.main(
                [
                    "reduce",
                    "--recording",
                    "run/suite.jsonl",
                    "--openapi",
                    str(path),
                    "--keep",
                    "keep.txt",
                    "--out",
                    "listed",
                ]
            )
            assert Path("listed/cover.txt").read_text().splitlines() == [listed]
        else:
            assert not path.exists() and not Path("called").exists()
            assert len(Path("run/pick/cover.txt").read_text().splitlines()) == 2
    else:
        with pytest.raises(SystemExit):
            cli.main(command)
        output = capfd.readouterr()
        assert "--openapi app" in output.err
        if case == "two":
            assert "POST /pets/{name}" in output.err
        assert "private app failure" not in output.out + output.err
        assert not path.exists() and not Path("run/pick").exists()


def test_app_option_requires_in_process_pytest(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from lesstests import cli

    with pytest.raises(SystemExit):
        cli.main(
            [
                "auto",
                "--upstream",
                "8000",
                "--out",
                str(tmp_path / "run"),
                "--openapi",
                "app",
                "--",
                sys.executable,
                "-V",
            ]
        )
    assert "--openapi app" in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


def test_app_reads_litestar_transport_and_ignores_outside_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    Path("httpx.py").write_text(HTTPX)
    Path("litestar/testing").mkdir(parents=True)
    Path("litestar/__init__.py").touch()
    Path("litestar/testing/transport.py").write_text("""
import httpx
from types import SimpleNamespace
class TestClientTransport:
    def __init__(self, app):
        self.client = SimpleNamespace(app=app)

    def handle_request(self, request):
        return SimpleNamespace(status_code=200, stream=SimpleNamespace(_stream=b'{}'))
""")
    Path("test_api.py").write_text("""
from types import SimpleNamespace
from litestar.testing.transport import TestClientTransport as Transport

class Litestar:
    __module__ = "litestar.app"

    def __init__(self):
        self.openapi_schema = self

    def to_schema(self):
        return {"openapi":"3.1.0", "paths":{"/pets/{name}":{"get":{}}}}

def send(app):
    url = SimpleNamespace(scheme="http", raw_path=b"/pets/alice")
    Transport(app).handle_request(SimpleNamespace(method="GET", url=url))

send(Litestar())
def test_pet():
    send(Litestar())
""")
    cli.main(["auto", "--in-process", "--out", "run", "--openapi", "app", "--", sys.executable, "-m", "pytest", "-q"])
    summary = json.loads(Path("run/pick/reduction.json").read_text())
    assert summary["routes"]["openapi"] == 1


@pytest.mark.parametrize("extra", [[], ["-n", "2"]])
def test_litestar_client_is_recorded_once_beside_other_clients(tmp_path: Path, extra: list[str]) -> None:
    """Requirement: Litestar's own test client needs no option and never gives two rows for one call."""
    (tmp_path / "httpx.py").write_text(HTTPX)
    for name, module, transport in [
        ("litestar/testing", "transport", "TestClientTransport"),
        ("starlette", "testclient", "_TestClientTransport"),
    ]:
        package = tmp_path / name
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package.parent / "__init__.py").touch()
        (package / f"{module}.py").write_text(f"""
import httpx
from types import SimpleNamespace

class {transport}:
    def __init__(self):
        self.client = SimpleNamespace(app=None)

    def handle_request(self, request):
        return SimpleNamespace(status_code=200, stream=SimpleNamespace(_stream=b"{module}"))
""")
    (tmp_path / "test_api.py").write_text("""
import asyncio
import httpx
from types import SimpleNamespace
from litestar.testing.transport import TestClientTransport
from starlette.testclient import _TestClientTransport

def request(path, stream=None):
    url = SimpleNamespace(scheme="http", raw_path=path)
    return SimpleNamespace(method="GET", url=url, stream=stream)

class Empty(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b""

def test_all():
    TestClientTransport().handle_request(request(b"/litestar"))
    _TestClientTransport().handle_request(request(b"/starlette"))
    asyncio.run(httpx.ASGITransport().handle_async_request(request(b"/asgi", Empty())))

def test_litestar():
    TestClientTransport().handle_request(request(b"/again"))
""")
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl", *extra)
    assert result.returncode == 0, result.stdout + result.stderr
    calls = SuiteRecording.load(tmp_path / "suite.jsonl").calls
    assert sorted((call.test, call.target, call.answer_body) for call in calls) == [
        ("test_api.py::test_all", "/asgi", b"got "),
        ("test_api.py::test_all", "/litestar", b"transport"),
        ("test_api.py::test_all", "/starlette", b"testclient"),
        ("test_api.py::test_litestar", "/again", b"transport"),
    ]


def test_the_recorder_never_imports_litestar_itself(tmp_path: Path) -> None:
    (tmp_path / "litestar").mkdir()
    (tmp_path / "litestar/__init__.py").write_text("raise RuntimeError('imported')")
    (tmp_path / "test_api.py").write_text("import sys\n\ndef test_quiet():\n    assert 'litestar' not in sys.modules\n")
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr


def test_app_option_stops_before_xdist_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    from lesstests import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p xdist.plugin -n 2")
    with pytest.raises(SystemExit):
        cli.main(["auto", "--in-process", "--out", "run", "--openapi", "app", "--", sys.executable, "-m", "pytest"])
    assert "serial pytest" in capfd.readouterr().err
    assert not Path("run/pick").exists()


@pytest.mark.parametrize("kind", ["flask", "ninja"])
def test_export_public_schema_keeps_existing_files(tmp_path: Path, kind: str) -> None:
    from lesstests.suite.plugin.lesstests_inprocess import Recorder

    doc = {"openapi": "3.1.0", "paths": {"/pets/{name}": {"get": {}}}}

    class APIFlask:
        __module__ = "apiflask.app"
        spec = doc

    class NinjaAPI:
        __module__ = "ninja.main"

        def get_openapi_schema(self, *, path_prefix: str) -> dict:
            assert path_prefix == ""
            return doc

    app = APIFlask() if kind == "flask" else NinjaAPI()
    recorder = Recorder.__new__(Recorder)
    recorder.path = tmp_path / "suite.jsonl"
    recorder.apps = {id(app): app}
    recorder._save_description()
    snapshot = tmp_path / "openapi.json"
    assert json.loads(snapshot.read_bytes()) == doc
    snapshot.write_bytes(b"existing")
    recorder.apps = {id(app): app}
    with pytest.raises(FileExistsError):
        recorder._save_description()
    assert snapshot.read_bytes() == b"existing"


@pytest.mark.parametrize("fresh", [True, False])
def test_app_factory_and_late_routes_are_read_after_teardown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh: bool
) -> None:
    from lesstests import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    Path("httpx.py").write_text(HTTPX)
    Path("test_api.py").write_text(f"""
from pathlib import Path
from types import SimpleNamespace
import pytest
import httpx

class FastAPI:
    __module__ = "fastapi.applications"

    def __init__(self, title):
        self.title = title
        self.paths = {{"/pets/{{name}}":{{"get":{{}}}}}}

    def openapi(self):
        assert Path("finished").exists()
        with Path("called").open("a") as out:
            out.write(self.title)
        return {{"openapi":"3.1.0", "info":{{"title":self.title}}, "paths": self.paths}}

shared = FastAPI("first")
@pytest.fixture
def app(request):
    current = FastAPI(request.param) if {fresh} else shared
    yield current
    if request.param == "last":
        Path("finished").touch()

@pytest.mark.parametrize("app", ["first", "last"], indirect=True)
def test_pet(app):
    assert not Path("called").exists()
    if not {fresh} and Path("seen").exists():
        app.paths["/late"] = {{"post":{{}}}}
    Path("seen").touch()
    transport = httpx.WSGITransport()
    transport.app = app
    url = SimpleNamespace(scheme="http", raw_path=b"/pets/alice")
    transport.handle_request(SimpleNamespace(method="GET", url=url, stream=SimpleNamespace(_stream=b"")))
""")
    cli.main(["auto", "--in-process", "--out", "run", "--openapi", "app", "--", sys.executable, "-m", "pytest", "-q"])
    document = json.loads(Path("run/openapi.json").read_bytes())
    assert document["info"]["title"] == "first"
    assert Path("called").read_text() == ("firstlast" if fresh else "first")
    assert ("/late" in document["paths"]) is (not fresh)
    assert Path("run/pick/cover.txt").is_file()


def test_excess_app_instances_stop_before_schema_generation(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from lesstests.suite.plugin.lesstests_inprocess import Recorder
    from lesstests.suite.plugin.lesstests_marks import TestWindow

    recorder = Recorder.__new__(Recorder)
    recorder.path = tmp_path / "suite.jsonl"
    recorder.apps = {}
    recorder.capture = True
    recorder.current = TestWindow("one")
    recorder.requests = []
    for _ in range(1001):
        recorder.start("GET", "/", client=SimpleNamespace(app=object()))
    with pytest.raises(pytest.UsageError, match="1,000"):
        recorder._save_description()
    assert not (tmp_path / "openapi.json").exists()


def test_an_app_error_while_the_client_reads_is_no_answer(tmp_path: Path) -> None:
    """Requirement: Newer Starlette raises the app's error after it sent a 500, and the test never gets that answer."""
    (tmp_path / "httpx.py").write_text("class SyncByteStream: pass\n")
    package = tmp_path / "starlette"
    package.mkdir()
    (package / "__init__.py").touch()
    (package / "testclient.py").write_text("""
import httpx
from types import SimpleNamespace

class _TestClientTransport:
    raises = True
    def handle_request(self, request):
        def body():
            yield b"Internal Server Error"
            if self.raises:
                raise RuntimeError("from the app")
        return SimpleNamespace(status_code=500, headers={"Content-Encoding": "br"}, stream=body())
""")
    (tmp_path / "test_app.py").write_text("""
from types import SimpleNamespace
import pytest
from starlette.testclient import _TestClientTransport

def send(raises):
    client = _TestClientTransport()
    client.raises = raises
    request = SimpleNamespace(method="GET", url=SimpleNamespace(scheme="http", raw_path=b"/pets"))
    return b"".join(client.handle_request(request).stream)

def test_raises():
    with pytest.raises(RuntimeError, match="from the app"):
        send(True)

def test_answer():
    assert send(False) == b"Internal Server Error"
""")
    result = _pytest(tmp_path, "-p", "lesstests.suite.plugin", "--lesstests-in-process", "suite.jsonl")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 requests, 0 outside tests, 1 unanswered, 0 streams not read to the end" in result.stdout
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == [
        Call("test_app.py::test_raises", "GET", "/pets", None),
        Call("test_app.py::test_answer", "GET", "/pets", 500, b"", b"Internal Server Error", codings=("", "br")),
    ]
