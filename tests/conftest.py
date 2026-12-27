import signal
import socket
from collections.abc import Iterator
from functools import partialmethod
from http.server import ThreadingHTTPServer

import pytest
from java_harness import JavaHarness


def pytest_configure() -> None:
    """Let the interrupt tests pass when a script starts pytest in the background."""
    # Such a shell job ignores SIGINT, and every process that a test starts would inherit that.
    if signal.getsignal(signal.SIGINT) is signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)


@pytest.fixture(autouse=True)
def quick_shutdown(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Let local HTTP servers notice shutdown within one short poll."""
    modules = {"test_proxy.py", "test_recording.py", "test_service.py", "test_watch.py", "test_release.py"}
    if request.path.name in modules and request.node.get_closest_marker("live") is None:
        serve = partialmethod(ThreadingHTTPServer.serve_forever, poll_interval=0.01)
        monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", serve)


@pytest.fixture
def refused_port() -> Iterator[int]:
    """Keep the port reserved without listening while the client connects."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        yield probe.getsockname()[1]


@pytest.fixture(scope="session")
def java_harness(tmp_path_factory: pytest.TempPathFactory) -> JavaHarness:
    """Compile the recording classes once, since each start of javac takes seconds."""
    return JavaHarness(tmp_path_factory.mktemp("java"))
