"""Bring each left out test back from time to time."""

import hashlib
import os
from datetime import date, datetime, timezone


class Rotation:
    """The day of one run and the tests whose turn it is. In run.cjs, rotate() follows the same rule."""

    VARIABLE = "LESSTESTS_DAY"

    def __init__(self, workdays: int) -> None:
        """Read the day once, so midnight cannot change the choice during a run.

        Raises:
            ValueError: If the day set by hand is no date.
        """
        self.workdays = workdays
        self.day = os.environ.get(self.VARIABLE) or datetime.now(timezone.utc).date().isoformat()
        try:
            day = date.fromisoformat(self.day)
        except ValueError:
            day = None
        if day is None or day.isoformat() != self.day:
            raise ValueError(f"Expected {self.VARIABLE} as a date such as 2026-12-28.")

        # Weekends keep the number of Friday. Otherwise some tests would always get a day without a push.
        weeks, weekday = divmod(day.toordinal() - 1, 7)
        self.number = weeks * 5 + min(weekday, 4)

    def due(self, test: str) -> bool:
        """Choose by the id alone, so every machine agrees and nothing is stored.

        Returns:
            Whether the test runs today.
        """
        turn = int(hashlib.sha256(test.encode(errors="replace")).hexdigest()[:8], 16)
        return (turn + self.number) % self.workdays == 0

    def summary(self, count: int) -> str:
        """Say what ran only for its turn and how to choose the same tests again.

        Returns:
            One line for the end of a daily run.
        """
        return f"{count} of these ran because it was their turn. Repeat this choice with {self.VARIABLE}={self.day}."
