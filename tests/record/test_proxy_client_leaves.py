"""An API must hear that its client left, also before it starts its answer."""

import socket
import threading
import time

import pytest

from lesstests.record.proxy import Address, RecordingProxy


@pytest.mark.parametrize("reset", [False, True])
def test_the_api_sees_a_client_that_leaves_before_the_answer(reset: bool) -> None:
    """Regression: The API side stayed open until the slow answer was ready, so a server could not stop."""
    heard: list[bytes] = []
    asked = threading.Event()

    def api(listener: socket.socket) -> None:
        connection, _ = listener.accept()
        with connection:
            connection.settimeout(3)
            while not connection.recv(4096).endswith(b"\r\n\r\n"):
                pass
            asked.set()
            heard.append(connection.recv(1))

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=api, args=(listener,))
        thread.start()
        with RecordingProxy(Address("127.0.0.1", 0), Address(*listener.getsockname())) as proxy:
            client = socket.create_connection(("127.0.0.1", proxy.port))
            client.sendall(b"GET /slow HTTP/1.1\r\nHost: x\r\n\r\n")
            assert asked.wait(3)
            if reset:
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\0\0\0\0\0\0\0")
            started = time.monotonic()
            client.close()
            thread.join()
            assert heard == [b""]
            assert time.monotonic() - started < 2
            exchanges, errors = proxy.log.take()
            while not errors and time.monotonic() - started < 3:
                time.sleep(0.01)
                exchanges, errors = proxy.log.take()
            assert len(errors) == 1
            assert not exchanges


def test_a_request_that_waits_behind_a_slow_answer_does_not_end_it() -> None:
    def api(listener: socket.socket) -> None:
        for _ in range(2):
            connection, _ = listener.accept()
            with connection, connection.makefile("rb") as lines:
                path = lines.readline().split()[1]
                while lines.readline() != b"\r\n":
                    pass
                time.sleep(0.2)
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n" + path)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = threading.Thread(target=api, args=(listener,))
        thread.start()
        with RecordingProxy(Address("127.0.0.1", 0), Address(*listener.getsockname())) as proxy:
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=3) as client:
                client.sendall(
                    b"GET /1 HTTP/1.1\r\nHost: x\r\n\r\nGET /2 HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
                )
                answer = b"".join(iter(lambda: client.recv(4096), b""))
            thread.join()
        assert answer.index(b"/1") < answer.index(b"/2")
