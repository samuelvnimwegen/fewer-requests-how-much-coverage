"""Forward local HTTP traffic to one verified HTTPS origin."""

import http.client
import re
import ssl
import sys
import threading
import zlib
from pathlib import Path
from urllib.parse import urlsplit

from lesstests.api_traffic.request_response import Headers, HttpRequest, HttpResponse


class LocalLinks:
    """Finds links in answers that lead a test from the proxy to the real address of a plain HTTP API."""

    _HEADERS = ("location", "content-location", "link", "refresh")
    _LARGEST = 8 * 1024 * 1024

    def __init__(self, host: str, port: int) -> None:
        """Match every usual name of this machine if the API runs on it."""
        names = {host, f"[{host}]"}
        if names & {"localhost", "127.0.0.1", "::1"}:
            names |= {"localhost", "127.0.0.1", "[::1]"}
        joined = b"|".join(re.escape(name.encode()) for name in sorted(names))
        self._link = re.compile(rb"//(?:[^/?#@\s]+@)?(?:%s):%d(?![0-9])" % (joined, port), re.I)
        self._address = f"{host}:{port}"
        self._port = b":%d" % port
        self._seen: set[str] = set()

    def check(self, response: HttpResponse) -> None:
        """Warn once per place, without printing the link itself."""
        for name, value in response.headers.pairs:
            if name.lower() in self._HEADERS and self._link.search(value.encode("latin-1")):
                self._warn(f"a {name.title()} header")
        body = response.body.data
        if (response.headers.get("Content-Encoding") or "").strip().lower() in ("gzip", "deflate"):
            try:
                body = zlib.decompressobj(zlib.MAX_WBITS | 32).decompress(body, self._LARGEST)
            except zlib.error:
                return
        # Looking for the port first keeps large bodies cheap.
        if self._port in body and self._link.search(body.replace(b"\\/", b"/")):
            self._warn("a body")

    def _warn(self, place: str) -> None:
        if place not in self._seen:
            self._seen.add(place)
            print(
                f"Warning: The API sent {place} with a link to its real address {self._address}. "
                "A test that follows it skips the proxy, and that call is missing from the recording. "
                "Let the API build its links from the Host header.",
                file=sys.stderr,
            )


class HttpsUpstream:
    """One HTTPS base URL and its connection and response policies."""

    _HTTP_VERSION = "The upstream must support HTTP/1.1. HTTP/2 only APIs cannot be recorded."
    _BYPASS = "Following it can bypass the proxy and leave requests out of the recording."

    def __init__(self, url: str, ca: Path | None = None) -> None:
        """Check the base URL and load trust roots before starting the proxy.

        Raises:
            ValueError: If the URL is invalid or the CA file cannot be loaded.
        """
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.port == 0
            or not re.fullmatch(r"(?:\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9_.-]+)(?::[0-9]+)?", parts.netloc)
            or not re.fullmatch(r"[!-~]+", url)
            or any(char in url for char in "?#\\")
        ):
            raise ValueError("Use https://host[:port][/base] without credentials, query or fragment.")
        # Check the resolver's label limits here so bad names cannot fail in a handler thread.
        try:
            parts.hostname.encode("idna")
        except UnicodeError as error:
            raise ValueError("Invalid HTTPS hostname. Check the length of each label.") from error
        self.host = parts.hostname
        self.port = parts.port or 443
        self._base = parts.path.rstrip("/")
        host = f"[{self.host}]" if ":" in self.host else self.host
        self.authority = host if self.port == 443 else f"{host}:{self.port}"
        try:
            self.context = ssl.create_default_context(cafile=ca)
        except OSError as error:
            raise ValueError(f"Cannot load the HTTPS trust roots from {ca or 'the system'}: {error}") from error
        self.context.set_alpn_protocols(["http/1.1"])
        self._link = re.compile(
            rb"//(?:[^/?#@\s]+@)?" + re.escape(host.encode()) + rb"(?::[0-9]+)?(?=$|[/?#\s\"'<>),])", re.I
        )
        self._warnings: set[str] = set()
        self._lock = threading.Lock()

    def request(self, local: HttpRequest) -> HttpRequest:
        """Apply the configured authority and path only to the outgoing request.

        Returns:
            The upstream request with a single Host header.
        """
        headers = Headers((("Host", self.authority), *local.headers.without("host").pairs))
        target = self._base + local.target if local.target.startswith("/") else local.target
        return HttpRequest(local.method, target, headers, local.body)

    def failed(self, error: OSError | http.client.HTTPException) -> None:
        """Explain TLS setup and protocol failures without printing request data."""
        if isinstance(error, ssl.SSLCertVerificationError):
            self._warn(
                "HTTPS certificate verification failed. Check the hostname and trust roots or use --upstream-ca."
            )
        elif isinstance(error, ssl.SSLError | http.client.BadStatusLine):
            self._warn(f"HTTPS handshake or response failed. {self._HTTP_VERSION}")

    def check(self, response: HttpResponse) -> None:
        """Warn about links and cookies that can change the test client's next request."""
        for name, value in response.headers.pairs:
            key = name.lower()
            if key == "set-cookie":
                attributes = {part.partition("=")[0].strip().lower() for part in value.split(";")[1:]}
                for attribute in ("Secure", "Domain"):
                    if attribute.lower() in attributes:
                        self._warn(f"A {attribute} cookie may not be sent back to the local HTTP proxy.")
            elif key == "location" and re.match(r"^(?:https?:)?//", value.strip(), re.I):
                self._warn(f"The API returned an absolute Location or redirect. {self._BYPASS}")
            elif key in ("link", "content-location", "refresh") and self._link.search(value.encode("latin-1")):
                self._warn(f"The API returned a {key.title()} header pointing to the upstream. {self._BYPASS}")
            elif key == "upgrade" and "h2" in value.lower():
                self._warn(self._HTTP_VERSION)
        if response.status == 505:
            self._warn(self._HTTP_VERSION)
        if response.body.data:
            self._check_body(response)

    def _check_body(self, response: HttpResponse) -> None:
        body = response.body.data
        encoding = (response.headers.get("Content-Encoding") or "identity").strip().lower()
        if encoding in ("gzip", "deflate"):
            # Bound the extra memory needed to inspect compressed answers.
            decoder = zlib.decompressobj(zlib.MAX_WBITS | 32)
            try:
                body = decoder.decompress(body, 8 * 1024 * 1024)
            except zlib.error:
                body = b""
            if not decoder.eof or decoder.unused_data:
                self._warn("Could not check the whole compressed body for links that bypass the proxy.")
        elif encoding != "identity":
            self._warn("Could not check this content encoding for links that bypass the proxy.")
            return
        if self._link.search(body.replace(b"\\/", b"/")):
            self._warn(f"The response body contains a link to the upstream. {self._BYPASS}")

    def _warn(self, message: str) -> None:
        with self._lock:
            if message not in self._warnings:
                self._warnings.add(message)
                print(f"watch: {message}", file=sys.stderr)
