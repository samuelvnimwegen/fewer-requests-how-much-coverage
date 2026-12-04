"""Host resources reserved by one lesstests process."""

import os
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True, slots=True)
class Lane:
    """Map default names and host ports to one isolated lane."""

    number: int

    @classmethod
    def current(cls) -> Self:
        """Read the process lane, defaulting to zero.

        Returns:
            The selected lane.

        Raises:
            ValueError: If the setting is not a nonnegative decimal integer.
        """
        raw = os.environ.get("LESSTESTS_LANE", "0")
        if not raw.isascii() or not raw.isdecimal():
            raise ValueError("LESSTESTS_LANE must be a nonnegative whole number")
        return cls(int(raw))

    def port(self, base: int) -> int:
        """Shift a host port.

        Returns:
            The port for this lane.

        Raises:
            ValueError: If the lane is too high for the port.
        """
        port = base + 100 * self.number
        if port > 65535:
            raise ValueError(f"LESSTESTS_LANE={self.number} exceeds the port range for {base}")
        return port

    def name(self, base: str) -> str:
        """Name a Docker resource in this lane.

        Returns:
            The original name in lane zero or the suffixed name.
        """
        return f"{base}-lane{self.number}" if self.number else base
