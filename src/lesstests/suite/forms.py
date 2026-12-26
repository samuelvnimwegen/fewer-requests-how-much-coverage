"""Recognize complete form requests in the headerless suite layout."""

import contextlib
import re
from email import policy
from email.errors import MessageError
from email.message import Message
from email.parser import BytesHeaderParser
from functools import cached_property, lru_cache
from typing import Any, Self, override
from urllib.parse import parse_qsl, unquote

from lesstests.coverage.traffic import Request


class PartHeader:
    """Say what a multipart part is called, both to count its field and to hide its value."""

    _PARSER = BytesHeaderParser(policy=policy.default)
    _NAME = re.compile(r"(?<![\w-])name\s*(\*[\d*\s]*)?=([^;]*)", re.IGNORECASE | re.ASCII)
    ERRORS = (MessageError, ValueError, RecursionError, IndexError)

    def __init__(self, data: bytes) -> None:
        """Read the header lines of one part, up to its blank line."""
        self._data = data

    @classmethod
    @lru_cache(maxsize=1024)
    def read(cls, data: bytes) -> Self:
        """Parse a header once, since the tests of a suite repeat the same ones.

        Returns:
            The shared header.
        """
        return cls(data)

    @cached_property
    def _message(self) -> Message:
        return self._PARSER.parsebytes(self._data)

    @cached_property
    def name(self) -> str:
        """The field name, or an empty text when the header is not clear enough to count."""
        message = self._message
        if message.defects or len(message.get_all("content-disposition", [])) != 1:
            return ""
        name = message.get_param("name", header="content-disposition")
        return name if message.get_content_disposition() == "form-data" and isinstance(name, str) else ""

    @cached_property
    def is_file(self) -> bool:
        """Whether the part has a file name."""
        return bool(self._message.get_param("filename", header="content-disposition"))

    @cached_property
    def possible_names(self) -> set[str]:
        """The counted name and every name a lenient server could see in a broken header."""
        names = set[str]()
        sections = list[tuple[float, str]]()
        for section, value in self._NAME.findall(self._data.decode("utf-8", "replace")):
            words = [word for word in re.split(r"[\"'\s=]+", value.replace("\\", "")) if word]
            names.update(map(unquote, words))
            if section and words:
                sections.append((float(re.sub(r"\D", "", section) or 0), words[-1]))
        names.add(unquote("".join(word for _, word in sorted(sections, key=lambda s: s[0]))))
        with contextlib.suppress(*self.ERRORS):
            names.add(self.name)
        return names


class SuiteRequest(Request):
    """Use the same field names and mode rules for JSON and URL encoded requests."""

    # A second raw `=` means a list like `a=1,b=2`, unless the value is a URL, a path or JSON.
    _pair = re.compile(
        r"[A-Za-z_][\w.%~-]*(\[[\w.%~-]*\])*="
        r"([A-Za-z][A-Za-z0-9+.-]*://.*|[/{\[].*|[^=]*=*|[A-Za-z0-9+.%_~*=\[\]-]*)",
        re.ASCII,
    )

    @cached_property
    @override
    def fields(self) -> list[tuple[str, Any]]:
        """Request fields, without filenames or multipart values."""
        if self.request_json is not None:
            return super().fields
        data = self.exchange.request.body.data
        # Match the closing line before trusting a boundary in the first 1 KiB.
        offset = 0
        for line in data[: 1024 + 74].split(b"\r\n"):
            if offset > 1024 or line.lower().startswith(b"content-disposition:"):
                break
            if line.startswith(b"--") and data.endswith((b"\r\n" + line + b"--", b"\r\n" + line + b"--\r\n")):
                try:
                    return self._parts(data, offset)
                except PartHeader.ERRORS:
                    return []
            offset += len(line) + 2
        if len(data) > 8 * 1024 * 1024 or not self._is_form(data):
            return []
        try:
            pairs = parse_qsl(
                data.decode("utf-8"), keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=4096
            )
        except ValueError:
            return []
        if any(not name for name, _ in pairs):
            return []
        return [("." + name.translate(self._escape), value) for name, value in pairs]

    @classmethod
    def _is_form(cls, data: bytes) -> bool:
        """Accept encoded pairs, and raw characters only when the names look like field names.

        A raw space stays out, since `name=John Doe` and `error=disk full` look the same.

        Returns:
            Whether the text can be read as a form.
        """
        if b"=" not in data or data.startswith(b"[") or re.search(rb"%(?![\da-fA-F]{2})", data) or cls._is_blob(data):
            return False
        if not re.search(rb"[^A-Za-z0-9+.%_~*=&\[\]-]", data):
            return True
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return " " not in text and text.isprintable() and all(map(cls._pair.fullmatch, text.split("&")))

    @staticmethod
    def _is_blob(data: bytes) -> bool:
        """Recognize a whole body of padded base64 or a padded token.

        Returns:
            Whether the final `=` is padding.
        """
        if re.fullmatch(rb"eyJ[^=]*=+", data):
            return True
        if not re.fullmatch(rb"[A-Za-z0-9+/_-]+={1,2}", data):
            return False
        mixed = all(re.search(kind, data) for kind in (rb"[A-Z]", rb"[a-z]", rb"[0-9]"))
        return data.endswith(b"==") or (mixed and len(data) % 4 == 0)

    @classmethod
    def _parts(cls, data: bytes, offset: int) -> list[tuple[str, Any]]:
        boundary = data[offset : offset + 74].partition(b"\r\n")[0]
        if boundary.endswith(b" ") or not re.fullmatch(rb"--[a-zA-Z0-9'()+_,./:=? -]{1,70}", boundary):
            return []
        fields = []
        marker = re.compile(rb"\r\n" + re.escape(boundary) + rb"(?=\r\n|--(?:\r\n|\Z))")
        start = offset + len(boundary) + 2
        for _ in range(1024):
            # Search past the upload without copying it into the header parser.
            end = data.find(b"\r\n\r\n", start, start + 8196)
            if end < 0:
                return []
            header = PartHeader.read(data[start : end + 4])
            if not header.name:
                return []
            path = "." + header.name.translate(cls._escape)
            fields.append((path, None))
            if header.is_file:
                fields.append((path + "[file]", None))
            match = marker.search(data, end + 4)
            if match is None:
                return []
            after = match.end()
            if data.startswith(b"--", after):
                return fields if len(data) - after <= 4 and data[after:] in (b"--", b"--\r\n") else []
            start = after + 2
        return []
