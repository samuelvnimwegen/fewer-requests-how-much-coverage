import json
import socket
import threading
import time
from pathlib import Path

import pytest

from lesstests.record import proxy as module
from lesstests.record.proxy import Address, RecordingProxy
from lesstests.suite.watch import EXCHANGES, Watch


def _serve(server: socket.socket, stop: threading.Event) -> None:
    client, _ = server.accept()
    with client:
        client.recv(4096)
        stop.wait(1.2)
        client.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        stop.wait(1.2)
        client.sendall(b"2\r\nok\r\n0\r\n\r\n")


@pytest.mark.parametrize("any_local", [False, True])
def test_watch_waits_as_long_as_the_test_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, any_local: bool) -> None:
    """Requirement: Long polling and quiet event streams only end when the API or the test ends them."""
    monkeypatch.setattr(module, "CONNECT_SECONDS", 0.5)
    stop = threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as api:
        port = api.getsockname()[1]
        thread = threading.Thread(target=_serve, args=(api, stop))
        thread.start()
        try:
            with (
                Watch(Address("127.0.0.1", 0), None if any_local else Address("127.0.0.1", port), tmp_path) as watch,
                socket.create_connection(("127.0.0.1", watch.port), timeout=5) as client,
            ):
                client.sendall(
                    b"GET http://127.0.0.1:%d/poll HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n\r\n"
                    % (port, port)
                )
                with client.makefile("rb") as stream:
                    assert stream.read().endswith(b"2\r\nok\r\n0\r\n\r\n")
        finally:
            stop.set()
            thread.join()
    rows = [json.loads(line) for line in (tmp_path / EXCHANGES).read_text().splitlines()]
    assert [row.get("status") for row in rows if "target" in row] == [200]


def test_a_recorder_with_a_limit_still_gives_up() -> None:
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1]), timeout=0.3) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        started = time.monotonic()
        client.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        assert client.recv(4096).startswith(b"HTTP/1.1 502")
        assert time.monotonic() - started < 3
        assert "timed out" in proxy.log.take()[1][0]
