"""A counter API and four tests that share it for one pytest run."""

import json
import os
from collections.abc import Iterator
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

PORT = int(os.getenv("COUNTER_PORT", "8765"))


class Counter(BaseHTTPRequestHandler):
    """Serve one counter in memory."""

    value = 0

    def do_POST(self) -> None:  # noqa: N802
        """Increment the counter."""
        Counter.value += 1
        self.do_GET()

    def do_DELETE(self) -> None:  # noqa: N802
        """Reset the counter."""
        Counter.value = 0
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        """Return the current value."""
        body = json.dumps({"count": Counter.value}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="session", autouse=True)
def api() -> Iterator[None]:
    """Start a fresh counter for each run.

    Yields:
        Control to the tests while the server runs.
    """
    with HTTPServer(("127.0.0.1", PORT), Counter) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,))
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()


def count(method: str) -> int:
    """Use the proxy when lesstests runs the suite and call the API directly otherwise.

    Returns:
        The counter after the request.
    """
    address = os.getenv("LESSTESTS_PROXY", f"http://127.0.0.1:{PORT}").removeprefix("http://")
    connection = HTTPConnection(address, timeout=5)
    try:
        connection.request(method, "/counter")
        return json.load(connection.getresponse())["count"]
    finally:
        connection.close()


def test_increment() -> None:
    """Leave the counter at one."""
    assert count("POST") == 1


def test_second_increment() -> None:
    """Rely on the previous test."""
    count("POST")
    assert count("GET") == 2


def test_reset() -> None:
    """Reset the counter."""
    assert count("DELETE") == 0


def test_empty() -> None:
    """Read the counter again."""
    assert count("GET") == 0
