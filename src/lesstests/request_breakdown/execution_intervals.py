"""The frame file: when each test body and each hook around the tests ran."""

import json
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar, Self

from lesstests.privacy import write_private


class ExecutionPhase(StrEnum):
    """What ran inside a frame."""

    BODY = "body"
    BEFORE_TEST = "before-test"
    AFTER_TEST = "after-test"
    SHARED = "shared"

    @property
    def around_test(self) -> bool:
        """Whether the frame is a hook that runs once per test."""
        return self in (ExecutionPhase.BEFORE_TEST, ExecutionPhase.AFTER_TEST)


@dataclass(frozen=True, slots=True)
class ExecutionInterval:
    """One run of a test body or hook, from start to end on the wall clock in nanoseconds.

    `group` is the test class or module. `test` is empty for a shared fixture and `hook` is empty for a body.
    """

    kind: ExecutionPhase
    hook: str
    test: str
    group: str
    start_ns: int
    end_ns: int
    thread: str = ""

    # A bool is an int to Python, so the reader checks the exact type.
    TYPES: ClassVar[dict[str, type]] = {
        "hook": str,
        "test": str,
        "group": str,
        "start_ns": int,
        "end_ns": int,
        "thread": str,
    }

    def to_dict(self) -> dict[str, Any]:
        """Turn the frame into one line of the frame file.

        Returns:
            The frame as a dict.
        """
        return asdict(self) | {"kind": self.kind.value}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a frame saved by `to_dict`.

        Returns:
            The frame.

        Raises:
            ValueError: If a field is missing, unknown or of the wrong type, or the frame ends before it starts.
        """
        fields: dict[str, Any] = {"thread": ""} | raw
        wrong = [name for name, kind in cls.TYPES.items() if type(fields.get(name)) is not kind]
        unknown = sorted(set(fields) - set(cls.TYPES) - {"kind"})
        if wrong or unknown:
            raise ValueError(f"missing or of the wrong type: {wrong}, unknown: {unknown}")
        fields["kind"] = ExecutionPhase(raw["kind"])
        frame = cls(**fields)
        if frame.end_ns < frame.start_ns:
            raise ValueError(f"frame ends before it starts: {raw}")
        return frame


class ExecutionIntervalFile:
    """A JSON Lines file with one finished frame per line."""

    def __init__(self, path: Path) -> None:
        """Point at the file, which may not exist yet."""
        self.path = path

    def read(self) -> list[ExecutionInterval]:
        """Read every frame.

        Returns:
            The frames in file order.

        Raises:
            ValueError: If a line is not a valid frame.
        """
        frames = []
        for number, line in enumerate(self.path.read_text(encoding="utf-8").split("\n"), start=1):
            if not line.strip():
                continue
            try:
                frames.append(ExecutionInterval.from_dict(json.loads(line)))
            except (KeyError, ValueError, TypeError) as error:
                raise ValueError(f"{self.path}:{number}: not a frame: {error}") from error
        return frames

    def write(self, frames: list[ExecutionInterval]) -> None:
        """Write the frames, replacing the file."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(frame.to_dict()) + "\n" for frame in frames]
        write_private(self.path, "".join(lines))
