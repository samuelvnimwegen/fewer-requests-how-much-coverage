"""The local API that a test runner calls when a test starts and ends."""

from http.server import BaseHTTPRequestHandler

from lesstests.running.journal import RunJournal
from lesstests.running.proxy import LocalServer
from lesstests.traffic.recording import Outcome


class TestBoundaryServer(LocalServer):
    """The small local API that a test runner calls when a test starts and ends.

    `POST /start` holds the test name in its body. `POST /passed`, `/failed` and `/skipped` end that test.
    """

    def __init__(self, journal: RunJournal) -> None:
        """Take a free port."""
        self.journal = journal
        super().__init__(("127.0.0.1", 0), _BoundaryHandler)


class _BoundaryHandler(BaseHTTPRequestHandler):
    """Answers 204, or 409 with the reason when a call does not fit the run."""

    server: TestBoundaryServer  # pyright: ignore[reportIncompatibleVariableOverride]

    def do_POST(self) -> None:
        """Open or close the test named in the body."""
        name = self.rfile.read(int(self.headers["Content-Length"])).decode()
        event, reason = self.path.strip("/"), b""
        try:
            if event == "start":
                self.server.journal.start(name)
            else:
                self.server.journal.end(name, Outcome(event))
        except ValueError as error:
            reason = str(error).encode()

            # The first reason explains the later ones.
            self.server.journal.broken = self.server.journal.broken or str(error)
        self.send_response(409 if reason else 204)
        self.send_header("Content-Length", str(len(reason)))

        # Java keeps the connection of an HTTP/1.0 answer for its next call, although this server closes it.
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(reason)

    def log_message(self, format: str, *args: object) -> None:
        """Print nothing between the lines of the test runner."""
