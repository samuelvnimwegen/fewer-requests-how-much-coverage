import contextlib
import socket
import struct
import threading
import time

import pytest

from lesstests.record.proxy import Address, RecordingProxy


@pytest.mark.parametrize("framing", [b"", b"Transfer-Encoding: chunked\r\n"])
def test_a_broken_answer_never_looks_complete(framing: bytes) -> None:
    """Requirement: Without a length only a reset tells the test that the answer broke off."""
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(b"GET /export HTTP/1.1\r\nHost: x\r\n\r\n")
        service, _ = api.accept()
        service.recv(4096)
        body = b"4\r\npart\r\n" if framing else b"part"
        service.sendall(b"HTTP/1.1 200 OK\r\n" + framing + b"\r\n" + body)
        got = b""
        while b"part" not in got:
            got += client.recv(4096)
        service.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        service.close()
        if framing:
            rest = client.recv(4096).removeprefix(b"\r\n")
            assert not rest
        else:
            with pytest.raises(ConnectionResetError):
                client.recv(4096)
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert len(errors) == 1


def test_a_complete_answer_without_a_length_still_ends_normally() -> None:
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
        contextlib.closing(client.makefile("rb")) as stream,
    ):

        def serve() -> None:
            service, _ = api.accept()
            with service:
                service.recv(4096)
                service.sendall(b"HTTP/1.1 200 OK\r\n\r\none")
                time.sleep(0.1)
                service.sendall(b"two")

        thread = threading.Thread(target=serve)
        thread.start()
        client.sendall(b"GET /export HTTP/1.1\r\nHost: x\r\n\r\n")
        assert stream.read().endswith(b"\r\n\r\nonetwo")
        thread.join()
        assert len(proxy.log.take()[0]) == 1
