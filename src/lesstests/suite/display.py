"""Keep credential values out of the text shown for a pick or a replay."""

import json
import re
from typing import Any
from urllib import parse

from lesstests.privacy import CREDENTIAL, NESTED_CREDENTIAL, message
from lesstests.suite.layout import Call, SuiteRecording, SuiteSource


class Display:
    """Remember values that may turn up again as a command, mode, path or test id."""

    # A script or page with a `=` is no form, and its words would hide ordinary text.
    _code = re.compile(rb"[\r\n;<>(){}\"']")

    def __init__(self, recording: SuiteRecording | None = None, source: SuiteSource | None = None) -> None:
        """Read the recorded fields without changing the items or the runner ids."""
        self.values: set[str] = set()
        calls = recording.calls if recording is not None else []
        for call in source if source is not None else calls:
            self._pairs(call.query)
            for body, coding in zip((call.request_body, call.answer_body), call.codings, strict=True):
                if not body:
                    continue
                value = Call.json_of(body, coding)
                if value is not None:
                    self._json(value)
                else:
                    self._form(Call.plain(body, coding))

        self.values.discard("")
        number = re.compile(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
        self.distinct = {
            v for v in self.values if len(v) >= 8 and not CREDENTIAL.fullmatch(v) and not number.fullmatch(v)
        }

    def _pairs(self, pairs: list[tuple[str, str]]) -> None:
        for name, value in pairs:
            if value and NESTED_CREDENTIAL.search(name):
                self._remember(value)

    def _multipart(self, data: bytes) -> None:
        """Hide credential parts even when a missing delimiter rules out counting the form."""
        # This module brings in the recorder, which would double the start of `repair`.
        from lesstests.suite.forms import PartHeader

        for header in re.finditer(rb"(?im)^content-disposition[ \t]*:[^\n]*(?:\n[ \t][^\n]*)*", data):
            limit = header.start() + 8196
            for line in (b"\r\n", b"\n"):
                end = data.find(line * 2, header.start(), limit)
                if end < 0:
                    continue
                names = PartHeader.read(header[0].rstrip(b"\r") + b"\r\n\r\n").possible_names
                if any(map(NESTED_CREDENTIAL.search, names)):
                    start, limit = end + 2 * len(line), end
                    stop = data.find(line + b"--", start)
                    self._remember(data[start : stop if stop >= 0 else None].decode("utf-8", "replace"))

    def _form(self, data: bytes) -> None:
        if data.startswith(b"--") or b"\n--" in data:
            self._multipart(data)
        # ASCII separators cannot split a UTF-8 character. Decode only values with a credential name.
        for field in data.split(b"&"):
            name, _, value = field.partition(b"=")
            if not value or self._code.search(name):
                continue
            if NESTED_CREDENTIAL.search(parse.unquote_plus(name.decode("utf-8", "replace"))):
                self._remember(parse.unquote_plus(value.decode("utf-8", "replace")))

    def _json(self, root: Any) -> None:
        pending = [(root, False)]
        while pending:
            value, hidden = pending.pop()
            if isinstance(value, dict):
                for name, child in value.items():
                    if hidden:
                        self._remember(name)
                    pending.append((child, hidden or bool(NESTED_CREDENTIAL.search(name))))
            elif isinstance(value, list):
                pending.extend((child, hidden) for child in value)
            elif hidden and value is not None:
                self._remember(value if isinstance(value, str) else json.dumps(value))

    def _remember(self, value: str) -> None:
        if value:
            self.values.update((value, json.dumps(value)[1:-1]))
            if value.lower().startswith(("bearer ", "basic ")):
                self.values.add(value.split(" ", 1)[1])
            for part in value.split(";"):
                if "=" in part:
                    self.values.add(part.partition("=")[2].strip(' "'))

    def cell(self, value: object, column: str) -> str:
        """Hide labelled credentials and their echoes before escaping a table cell.

        Returns:
            The printable cell.
        """
        text = str(value)
        decoded = parse.unquote(text)
        if column.startswith("Operation"):
            parts = decoded.partition(" ")[2].split("/")
        elif column == "Detail":
            parts = [decoded, decoded.partition(" ")[2].strip('"'), decoded.rpartition("command=")[2].strip('"')]
        else:
            parts = [decoded] if column == "Command" or column.lower().endswith("test") else []
        if self.values.intersection(parts) or any(v in text or v in decoded for v in self.distinct):
            return "(hidden)"
        return message(text)
