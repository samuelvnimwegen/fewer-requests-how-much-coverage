"""Keep credential values out of the text shown for a pick or a replay."""

import json
from typing import Any
from urllib.parse import parse_qsl, unquote

from lesstests.privacy import CREDENTIAL, message
from lesstests.suite.layout import Call, SuiteRecording


class Display:
    """Remember values that may turn up again as a command, mode, path or test id."""

    def __init__(self, recording: SuiteRecording) -> None:
        """Read the recorded fields without changing the items or the runner ids."""
        self.values: set[str] = set()
        for call in recording.calls:
            self._pairs(call.query)
            for body in (call.request_body, call.answer_body):
                if not body:
                    continue
                value = Call.json_of(body)
                if value is not None:
                    self._json(value)
                else:
                    self._pairs(parse_qsl(Call.plain(body).decode("utf-8", "replace")))

    def _pairs(self, pairs: list[tuple[str, str]]) -> None:
        for name, value in pairs:
            if CREDENTIAL.fullmatch(name) and value:
                self._remember(value)

    def _json(self, root: Any) -> None:
        pending = [(root, False)]
        while pending:
            value, hidden = pending.pop()
            if isinstance(value, dict):
                for name, child in value.items():
                    if hidden:
                        self._remember(name)
                    pending.append((child, hidden or bool(CREDENTIAL.fullmatch(name))))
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

    def cell(self, value: object) -> str:
        """Hide labelled credentials and their echoes before escaping a table cell.

        Returns:
            The printable cell.
        """
        text = str(value)
        decoded = unquote(text)
        if any(secret and (secret in text or secret in decoded) for secret in self.values):
            return "(hidden)"
        return message(text)
