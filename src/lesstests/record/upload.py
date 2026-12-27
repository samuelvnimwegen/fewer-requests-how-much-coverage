"""Pass a slow or large request body on while it still arrives."""

import contextlib
import select
import socket
import threading
from collections.abc import Callable, Iterator

from lesstests.api_traffic.request_response import Headers


class Upload:
    """Copies a body to the API in its own thread, so the API can answer before the body ends."""

    def __init__(
        self, parts: Iterator[bytes | None], start: bytes, client: socket.socket, trailers: Callable[[], Headers]
    ) -> None:
        """Take over a body after its first bytes. The trailers are known once the parts end."""
        self._data = bytearray(start)
        self.error: Exception | None = None
        self.complete = False
        self._parts = parts
        self._client = client
        self._trailers = trailers
        self._chunked = False

        # None once the API stops reading. The rest of the body is then read and dropped.
        self._api: socket.socket | None = None
        self._open: socket.socket | None = None
        self._thread = threading.Thread(target=self._copy, name="lesstests-upload", daemon=True)

    def start(self, api: socket.socket, *, chunked: bool) -> None:
        """Send the body after the headers went out, and return once an answer starts or the body ends."""
        # The HTTP client may close its own socket as soon as the answer ends.
        self._api = self._open = api.dup()
        self._chunked = chunked
        self._thread.start()
        while self._thread.is_alive() and not select.select([api], [], [], 0.05)[0]:
            pass

    def _copy(self) -> None:
        try:
            self._pass(bytes(self._data))
            for part in self._parts:
                if part and self._api is not None:
                    self._data += part
                    self._pass(part)
            if self._chunked:
                lines = "".join(f"{name}: {value}\r\n" for name, value in self._trailers().pairs)
                self._send(b"0\r\n" + lines.encode("latin-1") + b"\r\n")
            self.complete = self._api is not None
        except (OSError, ValueError, OverflowError) as error:
            self.error = error
            if self._api is not None:
                # The API must not take a broken body for a complete one.
                with contextlib.suppress(OSError):
                    self._api.shutdown(socket.SHUT_RDWR)

    def _pass(self, part: bytes) -> None:
        if part:
            self._send(b"%x\r\n%s\r\n" % (len(part), part) if self._chunked else part)

    def _send(self, data: bytes) -> None:
        if self._api is not None:
            try:
                self._api.sendall(data)
            except OSError:
                self._api = None

    def ended(self, seconds: float) -> bool:
        """Wait a moment for the end of the body.

        Returns:
            True if nothing more is read from the client.
        """
        self._thread.join(seconds)
        return not self._thread.is_alive()

    def take(self) -> bytes:
        """Hand the body over once, so a large one is not kept twice.

        Returns:
            Everything the client sent.
        """
        data = bytes(self._data)
        self._data.clear()
        return data

    def finish(self) -> None:
        """Read on after the answer until the client is done, or until the API hangs up."""
        if self._thread.ident is None:
            self._thread.start()
        while not self.ended(0.02) and self._api is not None and not select.select([self._api], [], [], 0.05)[0]:
            pass
        if not self.ended(0):
            # Unread data would reset the connection before the client reads the answer (RFC 9112, 9.6).
            for how, seconds in ((socket.SHUT_WR, 2), (socket.SHUT_RDWR, None)):
                with contextlib.suppress(OSError):
                    self._client.shutdown(how)
                self._thread.join(seconds)
        if self._open is not None:
            self._open.close()
