"""One HTTP request with its response, as the proxy saw them."""

import base64
import gzip
import json
import zlib
from dataclasses import dataclass, field, fields
from typing import Any, ClassVar, Self


@dataclass(frozen=True, slots=True)
class HttpMessage:
    """What a request and a response share: headers in the order they were sent, and a raw body."""

    SECRET_HEADERS: ClassVar = frozenset(
        {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key", "api_key"}
    )

    headers: tuple[tuple[str, str], ...] = field(default=(), kw_only=True)
    body: bytes = field(default=b"", kw_only=True)

    def header(self, name: str) -> str:
        """Look up the first header with this name, ignoring case.

        Returns:
            The value, or an empty text when the header is missing.
        """
        return next((value for key, value in self.headers if key.lower() == name.lower()), "")

    @property
    def plain(self) -> bytes:
        """The body without its compression, or nothing when it cannot be opened."""
        coding = self.header("Content-Encoding").lower()
        try:
            if "gzip" in coding:
                return gzip.decompress(self.body)
            return zlib.decompress(self.body) if "deflate" in coding else self.body
        except (OSError, EOFError, zlib.error):
            return b""

    @property
    def json(self) -> Any:
        """The decoded JSON body, or None when the body holds no JSON."""
        try:
            return json.loads(self.plain)
        except (ValueError, RecursionError):
            return None

    def to_dict(self) -> dict[str, Any]:
        """Turn the message into JSON friendly data. Values of secret headers are left out.

        Returns:
            The message as a dict.
        """
        raw: dict[str, Any] = {item.name: getattr(self, item.name) for item in fields(self)}
        raw["headers"] = [[k, "<redacted>" if k.lower() in self.SECRET_HEADERS else v] for k, v in self.headers]
        try:
            raw["body"] = {"text": self.body.decode()}
        except UnicodeDecodeError:
            raw["body"] = {"base64": base64.b64encode(self.body).decode()}
        return raw

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read a message written by `to_dict`.

        Returns:
            The message.
        """
        body = raw["body"]
        data = base64.b64decode(body["base64"]) if "base64" in body else body.get("text", "").encode()
        return cls(**raw | {"headers": tuple((name, value) for name, value in raw["headers"]), "body": data})


@dataclass(frozen=True, slots=True)
class HttpRequest(HttpMessage):
    """One request as the test sent it. The target is the path with its query."""

    method: str
    target: str


@dataclass(frozen=True, slots=True)
class HttpResponse(HttpMessage):
    """One response as the API sent it."""

    status: int
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Exchange:
    """A request and the response it got."""

    request: HttpRequest
    response: HttpResponse

    def to_dict(self) -> dict[str, Any]:
        """Turn the exchange into JSON friendly data.

        Returns:
            The exchange as a dict.
        """
        return {"request": self.request.to_dict(), "response": self.response.to_dict()}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Self:
        """Read an exchange written by `to_dict`.

        Returns:
            The exchange.
        """
        return cls(HttpRequest.from_dict(raw["request"]), HttpResponse.from_dict(raw["response"]))
