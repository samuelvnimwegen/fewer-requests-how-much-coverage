"""Pass an open WebSocket through the proxy without reading its messages."""

import contextlib
import socket
import struct
import threading
import time
from io import BufferedReader


class WebSocketPipe:
    """Copies raw bytes both ways until both sides are done.

    The readers may already hold bytes that came right after the headers, so the pipe reads from them.
    """

    def __init__(
        self, client: socket.socket, from_client: BufferedReader, api: socket.socket, from_api: BufferedReader
    ) -> None:
        """Take over both connections with their readers."""
        self._client = client
        self._from_client = from_client
        self._api = api
        self._from_api = from_api
        self._deadline: float | None = None

    def run(self) -> None:
        """Copy in both directions and return when both have ended."""
        for connection in (self._client, self._api):
            connection.settimeout(None)
        upward = threading.Thread(target=self._copy, args=(self._from_client, self._client, self._api), daemon=True)
        upward.start()
        self._copy(self._from_api, self._api, self._client)
        upward.join()

    def _copy(self, reader: BufferedReader, source: socket.socket, target: socket.socket) -> None:
        """Copy one direction. An end stays an end and a reset stays a reset."""
        while True:
            try:
                data = reader.read1(65536)
            except OSError:
                self._reset(target)
                return
            try:
                if not data:
                    target.shutdown(socket.SHUT_WR)
                    return
                target.sendall(data)
            except OSError:
                self._reset(source)
                return

    def _reset(self, connection: socket.socket) -> None:
        """Let this side end with a reset, since the other side is gone."""
        with contextlib.suppress(OSError):
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

            # This wakes the other direction without telling that side anything before the reset.
            connection.shutdown(socket.SHUT_RD)
        self._deadline = time.monotonic() + 1

    def check(self) -> None:
        """Free a direction that still waits to write one second after the other side was lost."""
        if self._deadline is not None and time.monotonic() >= self._deadline:
            self.stop()

    def stop(self) -> None:
        """End both directions at once."""
        for connection in (self._client, self._api):
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        """Close the connection to the API. The server closes the one to the client."""
        self._from_api.close()
        self._api.close()
