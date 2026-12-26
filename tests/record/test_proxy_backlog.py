import contextlib
import socket
import threading

import pytest

from lesstests.record.proxy import Address, RecordingProxy, _LoggingServer


def test_many_clients_can_connect_while_the_proxy_is_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: A burst of test clients waits in the queue of the port and is not turned away."""
    busy, release = threading.Event(), threading.Event()

    def wait(server: _LoggingServer) -> None:
        busy.set()
        release.wait(20)

    monkeypatch.setattr(_LoggingServer, "service_actions", wait)
    with contextlib.ExitStack() as stack:
        proxy = stack.enter_context(RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", 1)))
        stack.callback(release.set)
        assert busy.wait(5)
        for _ in range(100):
            stack.enter_context(socket.create_connection(("127.0.0.1", proxy.port), timeout=0.5))
