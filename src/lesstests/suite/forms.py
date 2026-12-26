"""Recognize complete form requests in the headerless suite layout."""

import re
from email import policy
from email.errors import MessageError
from email.parser import BytesHeaderParser
from functools import cached_property
from typing import Any, override
from urllib.parse import parse_qsl

from lesstests.coverage.traffic import Request


class SuiteRequest(Request):
    """Use the same field names and mode rules for JSON and URL encoded requests."""

    @cached_property
    @override
    def fields(self) -> list[tuple[str, Any]]:
        """Request fields, without filenames or multipart values."""
        if self.request_json is not None:
            return super().fields
        data = self.exchange.request.body.data
        # Include the two dashes after at most 1 KiB of preamble without copying the upload.
        offset = 0
        if not data.startswith(b"--") and (end := data.find(b"\r\n--", 0, 1024 + 2)) >= 0:
            offset = end + 2
        if data.startswith(b"--", offset) and b"\r\n" in data[offset : offset + 74]:
            try:
                return self._parts(data, offset)
            except (MessageError, ValueError, RecursionError, IndexError):
                return []
        if (
            len(data) > 8 * 1024 * 1024
            or b"=" not in data
            or re.search(rb"[^A-Za-z0-9+.%_~*=&\[\]-]|%(?![\da-fA-F]{2})", data)
        ):
            return []
        try:
            pairs = parse_qsl(
                data.decode("ascii"), keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=4096
            )
        except ValueError:
            return []
        if any(not name for name, _ in pairs):
            return []
        return [("." + name.translate(self._escape), value) for name, value in pairs]

    @classmethod
    def _parts(cls, data: bytes, offset: int) -> list[tuple[str, Any]]:
        boundary = data[offset : offset + 74].partition(b"\r\n")[0]
        if not re.fullmatch(rb"--[a-zA-Z0-9'()+_,./:=?-]{1,70}", boundary):
            return []
        fields = []
        parser = BytesHeaderParser(policy=policy.default)
        marker = b"\r\n" + boundary
        start = offset + len(boundary) + 2
        for _ in range(1024):
            # Search past the upload without copying it into the header parser.
            end = data.find(b"\r\n\r\n", start, start + 8196)
            if end < 0:
                return []
            message = parser.parsebytes(data[start : end + 4])
            if message.defects or len(message.get_all("content-disposition", [])) != 1:
                return []
            name = message.get_param("name", header="content-disposition")
            if message.get_content_disposition() != "form-data" or not isinstance(name, str) or not name:
                return []
            path = "." + name.translate(cls._escape)
            fields.append((path, None))
            if message.get_param("filename", header="content-disposition"):
                fields.append((path + "[file]", None))
            index = data.find(marker, end + 4)
            if index < 0:
                return []
            after = index + len(marker)
            if data.startswith(b"--", after):
                return fields if len(data) - after <= 4 and data[after:] in (b"--", b"--\r\n") else []
            if not data.startswith(b"\r\n", after):
                return []
            start = after + 2
        return []
