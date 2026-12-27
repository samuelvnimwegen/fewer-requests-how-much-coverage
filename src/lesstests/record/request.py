"""Read one request of a test."""

import re
import select
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from io import BufferedReader
from typing import cast
from urllib.parse import urlsplit

from lesstests.api_traffic.request_response import Body, Headers, HttpRequest
from lesstests.privacy import message as safe_message
from lesstests.record.connection import HOP_BY_HOP, _broken
from lesstests.record.server import _LoggingServer


class _RequestHandler(BaseHTTPRequestHandler):
    """Reads the headers and the body that a test sends."""

    raw_requestline: bytes
    _patience: float | None

    @property
    def _proxy(self) -> _LoggingServer:
        return cast("_LoggingServer", self.server)

    def log_message(self, format: str, *args: object) -> None:
        """Keep the console quiet, the recording holds every exchange."""

    def parse_request(self) -> bool:
        """Keep the original target bytes while the standard parser checks the request.

        Returns:
            Whether the standard HTTP parser accepted the request.
        """
        # The parser splits decoded text on Unicode whitespace. These two bytes can occur
        # inside UTF-8 characters, so protect them until the parser has checked the request.
        line = self.raw_requestline
        self.raw_requestline = line.replace(b"\x85", b"%85").replace(b"\xa0", b"%A0")
        try:
            if not super().parse_request():
                return False
            if _broken(self.headers):
                self.send_error(400, "Broken header line")
                return False
        finally:
            self.raw_requestline = line
        self.requestline = line.rstrip(b"\r\n").decode("latin-1")
        self.path = line.split()[1].decode("latin-1")
        self._accepted = True

        # The standard parser misses close in a list such as "close, TE".
        options = ",".join(self.headers.get_all("Connection", [])).lower().split(",")
        self.close_connection = self.close_connection or "close" in map(str.strip, options)
        return True

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Leave a row for a request that the parser refuses, since it never gets to the forwarding code."""
        if not self._accepted or (code == 501 and (message or "").startswith("Unsupported method")):
            start = b" ".join(self.raw_requestline[:200].split()[:2]).decode("latin-1")
            reason = f"{code} {message or self.responses[code][0]}"
            self._proxy.log.fail(f"The proxy refused {start}\n{reason}", self._proxy.log.request_time())
        super().send_error(code, message, explain)

    @property
    def _old(self) -> bool:
        return self.request_version < "HTTP/1.1"

    def _label(self) -> str:
        """Name the request in an error message.

        Returns:
            The method and target.
        """
        return safe_message(f"{self.command} {self.path}")

    @staticmethod
    def _origin_form(target: str) -> str:
        """Turn `https://host/a?b` into `/a?b`, the form RESTCov reads.

        Returns:
            The path with its query.
        """
        if not target.lower().startswith(("http://", "https://", "ws://")):
            return target
        parts = urlsplit(target)
        path = parts.path or "/"
        return f"{path}?{parts.query}" if "?" in target.partition("#")[0] else path

    def _request(self, body: Body) -> HttpRequest:
        """Build the request as it goes upstream and into the log.

        Returns:
            The request.
        """
        target = self._origin_form(self.path)

        # Without a path, OPTIONS asks about the whole server (RFC 9112, 3.2.4).
        if self.command == "OPTIONS" and re.fullmatch(r"https?://[^/?#]+", self.path, re.I):
            target = "*"
        headers = Headers(tuple(self.headers.items()))
        if self._old and headers.get("Host") is None:
            # The request goes on as HTTP/1.1, which needs a Host.
            host, port = self.connection.getsockname()[:2]
            called = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
            headers = Headers((("Host", urlsplit(self.path).netloc.rpartition("@")[2] or called), *headers.pairs))
        return HttpRequest(self.command, target, headers, body)

    def _ready(self) -> bool:
        """Check that a read returns without a long wait.

        Returns:
            True if the client sent more or closed, or if there is no limit on the wait.
        """
        if self._patience is None:
            return True
        self.connection.settimeout(0)
        try:
            if cast(BufferedReader, self.rfile).peek(1):
                return True
        finally:
            self.connection.settimeout(None)
        return bool(select.select([self.connection], [], [], max(0, self._patience - time.monotonic()))[0])

    def _body_parts(self) -> Iterator[bytes | None]:
        """Yield the body as it arrives, and None each time before a read that would take long.

        Raises:
            ValueError: If the framing is broken or unclear, or the client stops too early.
        """
        encodings = self.headers.get_all("Transfer-Encoding")
        if encodings:
            if len(encodings) != 1 or encodings[0].strip().lower() != "chunked":
                raise ValueError("Unsupported transfer encoding")
            yield from self._chunks()
            return
        values = ",".join(self.headers.get_all("Content-Length", ["0"])).split(",")
        lengths = {value.strip() for value in values}
        length = lengths.pop()
        if lengths or not length.isascii() or not length.isdecimal():
            raise ValueError("Invalid content length")
        yield from self._exact(int(length))

    def _exact(self, left: int) -> Iterator[bytes | None]:
        while left:
            if not self._ready():
                yield None
            part = cast(BufferedReader, self.rfile).read1(min(left, 1 << 20))
            if not part:
                raise ValueError("Incomplete request body")
            left -= len(part)
            yield part

    def _chunks(self) -> Iterator[bytes | None]:
        while True:
            if not self._ready():
                yield None
            line = self.rfile.readline().partition(b";")[0].strip()
            if not line or line.strip(b"0123456789abcdefABCDEF"):
                raise ValueError("Invalid chunk size")
            size = int(line, 16)
            if size == 0:
                if self.headers.get("Trailer"):
                    self._trailers = self._declared_trailers()
                else:
                    self._skip_trailers()
                return
            yield from self._exact(size)

            # Node sends the end of a chunk together with the next one.
            if not self._ready():
                yield None
            if self.rfile.readline(2) != b"\r\n":
                raise ValueError("Missing chunk terminator")

    def _declared_trailers(self) -> Headers:
        declared = {name.strip().lower() for line in self.headers.get_all("Trailer", []) for name in line.split(",")}
        pairs: list[tuple[str, str]] = []
        while (line := self.rfile.readline(65537)) != b"\r\n":
            name, colon, value = line.removesuffix(b"\r\n").decode("latin-1").partition(":")
            if not line.endswith(b"\r\n") or len(line) > 65536 or not colon or "\r" in value or "\n" in value:
                raise ValueError("Invalid request trailer")
            if name.lower() in declared and name.isascii() and all(32 < ord(char) < 127 for char in name):
                pairs.append((name, value.strip()))
        return Headers(tuple(pairs)).without(*HOP_BY_HOP, "host", "content-length", "x-lesstests-execution")

    def _skip_trailers(self) -> None:
        """Read the trailer headers up to the blank line, so the next request starts clean.

        Raises:
            ValueError: If the upload ends before the blank line.
        """
        while (line := self.rfile.readline()) != b"\r\n":
            if not line:
                raise ValueError("Incomplete chunk trailers")
