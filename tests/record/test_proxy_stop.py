import socket
import time

import pytest

from lesstests.record.proxy import Address, RecordingProxy


@pytest.mark.parametrize("leaves", [False, True])
def test_a_part_of_an_answer_is_not_recorded_as_a_whole_one(leaves: bool) -> None:
    """Requirement: Stopping, or a test that gives up, must not turn half an answer into a normal row."""
    with (
        socket.create_server(("127.0.0.1", 0)) as api,
        RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", api.getsockname()[1])) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as client,
    ):
        client.sendall(b"GET /report HTTP/1.1\r\nHost: x\r\n\r\n")
        service, _ = api.accept()
        with service:
            service.recv(4096)
            service.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\npart")
            got = b""
            while b"part" not in got:
                got += client.recv(4096)
            if leaves:
                client.close()
            else:
                proxy.stop()
            exchanges, errors = proxy.log.take()
            limit = time.monotonic() + 5
            while not exchanges and not errors and time.monotonic() < limit:
                time.sleep(0.05)
                exchanges, errors = proxy.log.take()
    assert not exchanges
    assert len(errors) == 1
    assert "4 of 10 bytes" in errors[0]
