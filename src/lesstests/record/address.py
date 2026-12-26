"""The address of a proxy or an API."""

import contextlib
from dataclasses import dataclass
from ipaddress import ip_address


@dataclass(frozen=True, slots=True)
class Address:
    """A host and port on this machine."""

    host: str
    port: int

    def loopback(self) -> "Address":
        """Validate a local address without looking up any host name.

        Returns:
            The numeric address to bind or connect to.

        Raises:
            ValueError: If the host is outside the loopback range.
        """
        if self.host.lower() == "localhost":
            return Address("127.0.0.1", self.port)
        with contextlib.suppress(ValueError):
            ip = ip_address(self.host)
            if (ip.version == 4 and ip.is_loopback) or str(ip) == "::1":
                return Address(str(ip), self.port)
        raise ValueError("any-local requires a loopback address (localhost, 127.x.x.x or ::1).")
