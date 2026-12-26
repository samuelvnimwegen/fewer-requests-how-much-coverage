"""Save progress without exposing incomplete JSON to a resumed command."""

import json
from pathlib import Path
from typing import Any


class JsonCheckpoint:
    """A JSON file whose presence tells a later run to reuse work."""

    @staticmethod
    def write(path: Path, data: Any, indent: int | None = 1) -> None:
        """Publish the new file only once all its contents have been written."""
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=indent), encoding="utf-8")
        temporary.replace(path)
