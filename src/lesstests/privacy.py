"""Protect recording files and hide common credential assignments in messages."""

import contextlib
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
# A form writes nested fields as one name, like `user[password]`, `token[0]` or `user.password`.
NESTED_CREDENTIAL = re.compile(rf"(?<![^\[\].])(?:{CREDENTIAL.pattern})(?![^\[\].])", re.I)
ASSIGNMENT = re.compile(
    rf"""(?<![a-z0-9])(?:{CREDENTIAL.pattern})(?:["'\\\]]*\s*[:=]|\]?(?:\[[^\[\]\s]*\])+=)|"""
    rf"""\bBearer\s+|://[^/\s]+@|--(?:{CREDENTIAL.pattern})\s+""",
    re.I,
)


def message(text: str) -> str:
    """Keep the diagnostic before a credential and omit the rest of that line.

    Returns:
        The message or a visible replacement.
    """
    lines = text.split("\n")
    for index, line in enumerate(lines):
        decoded = unquote_plus(line)
        if match := ASSIGNMENT.search(decoded):
            lines[index] = decoded[: match.start()] + "(hidden)"
            tail = re.sub(r"\\.", "", decoded[match.end() :])
            if any(tail.count(quote) % 2 for quote in ("'", '"')):
                return "\n".join(lines[: index + 1])
    return "\n".join(lines)


def private_file(path: Path, buffering: int = -1, *, exclusive: bool = False) -> TextIOWrapper:
    """Open a recording for writing with owner access on Unix.

    Returns:
        A UTF-8 text stream.
    """
    file = open(  # noqa: SIM115
        path,
        "x" if exclusive else "w",
        buffering=buffering,
        encoding="utf-8",
        opener=lambda name, flags: os.open(name, flags, 0o600),
    )
    # A writable file from a container can belong to another user.
    if hasattr(os, "fchmod") and stat.S_ISREG(os.fstat(file.fileno()).st_mode):
        with contextlib.suppress(PermissionError):
            os.fchmod(file.fileno(), 0o600)
    return file


def write_private(path: Path, text: str) -> None:
    """Save complete data for the next command in a private file."""
    with private_file(path) as file:
        file.write(text)
