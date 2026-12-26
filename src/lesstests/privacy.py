"""Protect recording files and hide common credential assignments in messages."""

import os
import re
import stat
from io import TextIOWrapper
from pathlib import Path
from urllib.parse import unquote_plus

CREDENTIAL = re.compile(
    r"(?:proxy[-_]?)?authorization|(?:set[-_]?)?cookie|(?:x[-_]?)?api[-_]?key|password|passwd|"
    r"(?:client[-_]?)?secret|(?:(?:access|refresh|id|auth)[-_]?)?token",
    re.I,
)
ASSIGNMENT = re.compile(
    rf"""(?<![a-z0-9])(?:{CREDENTIAL.pattern})["'\\\]]*\s*[:=]|\bBearer\s+|://[^/\s]+@|--(?:{CREDENTIAL.pattern})\s+""",
    re.I,
)


def message(text: str) -> str:
    """Hide the whole message when a quoted value or a cookie could span several words.

    Returns:
        The message or a visible replacement.
    """
    return "(hidden)" if ASSIGNMENT.search(unquote_plus(text)) else text


def _owner_only(path: str, flags: int) -> int:
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        # The creation mode does not apply when replacing an older recording.
        if hasattr(os, "fchmod") and stat.S_ISREG(os.fstat(fd).st_mode):
            os.fchmod(fd, 0o600)
    except OSError:
        os.close(fd)
        raise
    return fd


def private_file(path: Path, buffering: int = -1) -> TextIOWrapper:
    """Open a recording for writing with owner access on Unix.

    Returns:
        A UTF-8 text stream.
    """
    return open(path, "w", buffering=buffering, encoding="utf-8", opener=_owner_only)  # noqa: SIM115


def write_private(path: Path, text: str) -> None:
    """Save complete data for the next command in a private file."""
    with private_file(path) as file:
        file.write(text)
