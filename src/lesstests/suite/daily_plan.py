"""Read reviewed plans without importing a runner or the coverage solver."""

import json
import re
from pathlib import Path


class DailyPlan:
    """The recorded files and the kept tests responsible for each omission."""

    def __init__(self, path: Path) -> None:
        """Check identifiers, source hashes and links before using the plan.

        Raises:
            ValueError: If the plan is malformed.
        """
        try:
            plan = json.loads(path.read_text(encoding="utf-8"))
            self.recorded: int = plan["recorded"]
            self.sources: dict[str, str | None] = plan["sources"]
            self.dropped: dict[str, list[str]] = plan["dropped"]
            if (
                plan["version"] != 1
                or not isinstance(self.recorded, int)
                or not isinstance(self.sources, dict)
                or not isinstance(self.dropped, dict)
                or any(value is not None and not re.fullmatch("[a-f0-9]{64}", value) for value in self.sources.values())
                or any(
                    not self.sources.get(test)
                    or not isinstance(owners, list)
                    or not owners
                    or any(owner in self.dropped or not self.sources.get(owner) for owner in owners)
                    for test, owners in self.dropped.items()
                )
            ):
                raise ValueError(f"Invalid daily plan {path}")
        except (KeyError, TypeError) as error:
            raise ValueError(f"Invalid daily plan {path}") from error
