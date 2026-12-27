"""Import a HAR capture in which each page represents one API test."""

import base64
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from lesstests.suite.layout import Call, SuiteRecording


class HarImport:
    """Assign entries only by their explicit page references."""

    def __init__(self) -> None:
        """Count requests without answers and bodies missing from the capture."""
        self.unanswered = self.missing = 0

    def read(self, path: Path) -> SuiteRecording:
        """Read a capture in page order, keeping the entries in file order.

        Returns:
            One test for each declared page.

        Raises:
            ValueError: If pages are ambiguous or a required field is invalid.
        """
        self.unanswered = self.missing = 0
        try:
            log = json.loads(path.read_text("utf-8-sig"))["log"]
            pages, entries = log.get("pages"), log.get("entries")
            if not isinstance(pages, list) or not pages:
                raise ValueError("Expected HAR log.pages with one page per API test")
            if not isinstance(entries, list) or not entries:
                raise ValueError("Expected requests in HAR log.entries")
            outcomes: dict[str, str] = {}
            for page in pages:
                test = page.get("id")
                if not isinstance(test, str) or not test.strip() or test != test.strip() or len(test.splitlines()) != 1:
                    raise ValueError("Each HAR page needs a nonempty id on one line without outer spaces")
                if test in outcomes:
                    raise ValueError("HAR page ids must be unique")
                outcomes[test] = "skipped"
            calls = []
            for entry in entries:
                test = entry.get("pageref")
                if not isinstance(test, str) or test not in outcomes:
                    raise ValueError("Each HAR entry needs a pageref that matches a declared page")
                call = self._call(test, entry["request"], entry["response"])
                calls.append(call)
                if call.status is None:
                    self.unanswered += 1
                    outcomes[test] = "failed"
                elif outcomes[test] != "failed":
                    outcomes[test] = "passed"
        except (AttributeError, KeyError, TypeError) as error:
            raise ValueError("Expected HAR pages and entries with a request and response") from error
        return SuiteRecording(list(outcomes), outcomes, calls, unanswered=self.unanswered)

    def _call(self, test: str, request: dict[str, Any], response: dict[str, Any]) -> Call:
        """Read one HTTP exchange, excluding headers and the URL authority.

        Returns:
            A call, with an empty status if there was no final answer.

        Raises:
            ValueError: If the method, URL or status is invalid.
        """
        method, url, status = request["method"], request["url"], response["status"]
        if not isinstance(method, str) or not method.strip() or not isinstance(url, str):
            raise ValueError("Expected a HAR request method and URL")
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("Expected an absolute HTTP or HTTPS URL in the HAR")
        target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        sent = self._body(request.get("postData"), request.get("bodySize"))
        if status is not None and type(status) is not int:
            raise ValueError("Expected an integer HAR response status or null")
        if status is None or status in {0, -1} or (100 <= status < 200 and status != 101):
            return Call(test, method, target, None, sent)
        if not 100 <= status <= 599:
            raise ValueError("Invalid HAR response status")
        answer = self._body(response.get("content"), response.get("bodySize"))
        return Call(test, method, target, status, sent, answer)

    def _body(self, body: dict[str, Any] | None, size: int | None) -> bytes:
        """Read captured text or base64 without guessing omitted content.

        Returns:
            The available bytes.

        Raises:
            ValueError: If the text or encoding is invalid.
        """
        if body is None or body.get("text") is None:
            if (body and (body.get("params") or body.get("size", 0) > 0)) or (size and size > 0):
                self.missing += 1
            return b""
        text = body["text"]
        if not isinstance(text, str):
            raise ValueError("Expected HAR body text")
        if body.get("encoding") == "base64":
            data = base64.b64decode("".join(text.split()), validate=True)
        elif body.get("encoding"):
            raise ValueError("Expected plain text or base64 in HAR content")
        else:
            data = text.encode("utf-8")
        if not data and body.get("size", 0) > 0:
            self.missing += 1
        return data
