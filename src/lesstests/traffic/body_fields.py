"""Reads the fields of a JSON, form, upload or XML body."""

import re
from collections.abc import Iterator
from contextlib import suppress
from typing import Any
from urllib.parse import parse_qsl
from xml.etree import ElementTree

from lesstests.traffic.http_exchange import HttpMessage


class JsonFields:
    """Walks a JSON value."""

    @staticmethod
    def leaves(value: Any) -> Iterator[tuple[str, Any]]:
        """Read every leaf, with all entries of a list under one path.

        Yields:
            The path, like `.pets[].name`, and the value.
        """
        # A stack in place of recursion, so a deeply nested body cannot hit the recursion limit.
        stack = [("", value)]
        while stack:
            path, value = stack.pop()
            if isinstance(value, dict) and value:
                stack.extend((f"{path}.{key}", child) for key, child in value.items())
            elif isinstance(value, list) and value:
                stack.extend((f"{path}[]", child) for child in value)
            elif path:
                yield path, value


class BodyFields:
    """Reads the fields of a JSON, form, upload or XML body."""

    UPLOAD = re.compile(rb'form-data;[^\r\n]*?\bname="([^"\r\n]*)"', re.IGNORECASE)

    @classmethod
    def read(cls, message: HttpMessage) -> list[tuple[str, Any]]:
        """Read every field with its value. An upload shows only its names.

        Returns:
            The path and the value of each field.
        """
        # Some clients, like curl and urllib, call every body a form, so JSON goes first.
        if (value := message.json) is not None:
            return list(JsonFields.leaves(value))
        kind = message.header("Content-Type").lower()
        if "x-www-form-urlencoded" in kind:
            return parse_qsl(message.plain.decode(errors="replace"), keep_blank_values=True)
        if "multipart/form-data" in kind:
            return [(name.decode(errors="replace"), None) for name in cls.UPLOAD.findall(message.body)]
        if "xml" in kind:
            with suppress(ElementTree.ParseError):
                return list(cls.xml(ElementTree.fromstring(message.plain)))
        return []

    @classmethod
    def xml(cls, node: ElementTree.Element, above: str = "") -> Iterator[tuple[str, str]]:
        """Walk the attributes and elements below a node.

        Yields:
            The path, like `tags.tag.name` or `tags.@id`, and the text.
        """
        yield from ((f"{above}@{name}", value) for name, value in node.items())
        for child in node:
            yield above + child.tag, child.text or ""
            yield from cls.xml(child, f"{above}{child.tag}.")
