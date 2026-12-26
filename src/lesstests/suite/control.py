"""Receive serial test boundaries on a separate local HTTP port."""

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from lesstests.privacy import private_file, write_private


class Control:
    """Collect complete, unique test windows on the proxy's clock."""

    def __init__(self, path: Path, port: int) -> None:
        """Reserve a marks path and a loopback port for this run."""
        self.validate_port(port)
        self.path = path
        self.port = port
        self._phase = "manual"
        self._active: tuple[str, int] | None = None
        self._attempts: list[dict[str, object]] = []
        self._marks: dict[str, dict[str, object]] = {}
        self._error = ""
        self._lock = threading.Lock()
        self._offset = time.time_ns() - time.monotonic_ns()
        self._last = 0

    @staticmethod
    def send(port: int, event: str, test: str) -> None:
        """Wait for the local control port to acknowledge a test boundary.

        Raises:
            ValueError: If the control port rejects the mark.
        """
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("POST", f"/{event}", test.encode())
            if connection.getresponse().status != 204:
                raise ValueError(f"Control port rejected {event} for a test. Discard this run.")
        finally:
            connection.close()

    @staticmethod
    def validate_port(port: int) -> None:
        """Check the port before building listeners or opening logs.

        Raises:
            ValueError: If the port is out of range.
        """
        if not 0 <= port <= 65535:
            raise ValueError("Use a port from 0 to 65535 for --control.")

    def now(self) -> int:
        """Order requests and marks even if the system clock changes or two readings tie.

        Returns:
            Nanoseconds on a monotonic clock aligned with the start of the run.
        """
        with self._lock:
            self._last = max(self._last + 1, self._offset + time.monotonic_ns())
            return self._last

    def start(self) -> None:
        """Listen for local callbacks and block joining until a clean stop."""
        self._server = _Server(self)
        self.port = self._server.server_port
        try:
            self._invalidate("Control recording is still running or was interrupted. Stop watch before joining.")
            self._thread = threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True)
            self._thread.start()
        except BaseException:
            self._server.server_close()
            raise

    def _invalidate(self, message: str) -> None:
        write_private(self.path, json.dumps({"control_error": message}) + "\n")

    def stop(self) -> None:
        """Publish the complete marks together so a partial run never looks successful.

        Raises:
            ValueError: If the run had no tests or an invalid or unfinished test.
        """
        self._server.shutdown()
        self._thread.join()
        self._server.server_close()
        if not self._error and self._active:
            self._error = f"Test {self._active[0]!r} has no end mark."
        if self._phase == "running":
            reason = self._error or "The runner did not finish."
            self._error = f"{reason} Record the full suite again."
        if self._error or not self._marks:
            message = self._error or "No test marks received on the control port."
            self._invalidate(message)
            raise ValueError(message)
        with TemporaryDirectory(dir=self.path.parent) as folder:
            pending = Path(folder) / self.path.name
            with private_file(pending) as file:
                for mark in (*self._attempts, *self._marks.values()):
                    file.write(json.dumps(mark) + "\n")
            pending.replace(self.path)

    def receive(self, event: str, data: bytes | None) -> str:
        """Process callbacks serially and keep the first error for the whole run.

        Returns:
            An empty string on success or the reason the run cannot be joined.
        """
        if data is None and not self._error:
            self._error = "Send a complete body with a content length."
        if data is not None and not self._error:
            try:
                self._error = self._mark(event, data.decode("utf-8"))
            except UnicodeDecodeError:
                self._error = "Send the test id as UTF-8."
        return self._error

    def _mark(self, event: str, test: str) -> str:
        if self._phase == "done":
            return "The recording already finished."
        if event in ("/begin", "/done") and test:
            return "Send an empty body with a content length for run boundaries."
        if event == "/begin":
            if self._phase != "manual" or self._active or self._marks:
                return "Begin once before the first test."
            self._phase = "running"
            return ""
        if event == "/done":
            if self._phase != "running" or self._active or not self._marks:
                return "Finish only after begin and all test outcomes."
            self._phase = "done"
            return ""
        if not test or test != test.strip() or len(test.splitlines()) != 1 or "\x00" in test:
            return "Send one nonempty test id without surrounding whitespace."
        if event in ("/start", "/retry"):
            if self._active:
                return "Tests overlap or an end mark is missing. Run tests serially."
            if event == "/retry":
                if test not in self._marks:
                    return "Cannot retry a test without a completed attempt."
                self._attempts.append({**self._marks[test], "row": "retry"})
            elif test in self._marks:
                return "Duplicate test id. Use unique names and disable retries."
            self._active = test, self.now()
        elif event in ("/passed", "/failed", "/skipped"):
            if not self._active or self._active[0] != test:
                return "End mark does not match the running test."
            self._marks[test] = {
                "test": test,
                "start_ns": self._active[1],
                "end_ns": self.now(),
                "outcome": event[1:],
            }
            self._active = None
        else:
            return "Use /start or an outcome of /passed, /failed or /skipped."
        return ""


class _Server(HTTPServer):
    def __init__(self, control: Control) -> None:
        self.control = control
        super().__init__(("127.0.0.1", control.port), _Handler)


class _Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, format: str, *args: object) -> None:
        """Keep local test ids out of the console."""

    def do_POST(self) -> None:  # noqa: N802
        """Receive a bounded id from a local runner without accepting browser posts."""
        server = cast(_Server, self.server)
        if "Origin" in self.headers or self.headers.get_all("Host") != [f"127.0.0.1:{server.server_port}"]:
            self.send_error(403, "Use the printed loopback address from the test runner")
            return
        lengths = self.headers.get_all("Content-Length", [])
        data = None
        if len(lengths) == 1 and "Transfer-Encoding" not in self.headers:
            length = lengths[0]
            if len(length) <= 5 and length.isascii() and length.isdecimal() and int(length) <= 65536:
                data = self.rfile.read(int(length))
                if len(data) != int(length):
                    data = None
        error = server.control.receive(self.path, data)
        if error:
            self.send_error(400, error)
        else:
            self.send_response(204)
            self.send_header("Connection", "close")
            self.end_headers()
