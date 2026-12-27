"""Forward to whatever port on this machine a request names."""

import http.client
import re
from urllib.parse import urlsplit

from lesstests.record.address import Address
from lesstests.record.connection import _HttpConnection
from lesstests.record.forwarding import _PlainHandler


class _LoopbackHandler(_PlainHandler):
    """Choose one numeric loopback address per request or CONNECT tunnel."""

    _destination: Address

    @staticmethod
    def _address(authority: str) -> Address:
        match = re.fullmatch(r"(?:\[([a-fA-F0-9:.]+)\]|([a-zA-Z0-9.]+))(?::([0-9]{1,5}))?", authority)
        if not match or not 1 <= (port := int(match[3] or 80)) <= 65535:
            raise ValueError("Invalid host or port.")
        return Address(match[1] or match[2], port).loopback()

    def _check_destination(self) -> None:
        if self._tunnel:
            if not self.path.startswith("/") or self.path.startswith("//"):
                raise ValueError("Expected a path inside CONNECT.")
        elif self.command == "CONNECT":
            self._destination = self._address(self.path)
        else:
            try:
                url = urlsplit(self.path)
            except ValueError as error:
                raise ValueError("Invalid absolute URL.") from error
            if url.scheme not in ("http", "ws") or not url.netloc or "#" in self.path:
                raise ValueError("Expected an absolute HTTP URL.")
            self._destination = self._address(url.netloc)
        target = self._destination
        if (target.host, target.port) == self._proxy.server_address[:2]:
            raise ValueError("Cannot forward to the proxy itself.")
        hosts = self.headers.get_all("Host", [])
        if len(hosts) > 1 or (hosts and self._address(hosts[0]) != target):
            raise ValueError("Host does not match the destination.")

    def parse_request(self) -> bool:
        """Check the target before reading a body or accepting CONNECT.

        Returns:
            Whether the request can go to the requested local server.
        """
        if not super().parse_request():
            return False
        try:
            self._check_destination()
        except ValueError as error:
            message = f"any-local refused the request. {error}"
            self._proxy.log.fail(message)
            self.send_error(403, message)
            return False
        del self.headers["Proxy-Authorization"]
        return True

    def _connect(self) -> http.client.HTTPConnection:
        return _HttpConnection(self._destination.host, self._destination.port).limit(None)
