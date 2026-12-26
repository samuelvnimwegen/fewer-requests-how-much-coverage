"""Serve recorded answers in order or edit replies from a live API."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, replace
from http import HTTPStatus
from threading import Lock

from lesstests.faults.faults import FaultFamily, JsonDocument, ResponseFaults
from lesstests.http.exchange import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.record.proxy import Address, Proxy, _ForwardingHandler, _ProxyServer
from lesstests.suite.layout import Call


@dataclass(frozen=True)
class Probe:
    """One or more changes to one answer, with the answer index starting at zero."""

    index: int
    changes: tuple[FaultFamily, ...]

    @classmethod
    def groups(cls, index: int, operation: str, call: Call) -> Iterator["Probe"]:
        """Keep edits on the same level together so none hides another.

        Yields:
            Status first, then values, lists and missing fields.
        """
        faults = ResponseFaults(operation, call.exchange)
        yield cls(index, (faults.status,))
        groups: dict[tuple[str, int], dict[FaultFamily, None]] = defaultdict(dict)
        if document := JsonDocument.read(faults.exchange):
            for candidate in faults.candidates(document):
                family = candidate.family
                kind = family.kind if family.change in {"missing field", "empty list"} else "value"
                groups[kind, len(family.path)][family] = None
        elif faults.exchange.response.body.data and call.method != "HEAD":
            yield cls(index, (replace(faults.status, change="empty body"),))
        for key in sorted(groups, key=lambda group: group[0] == "missing field"):
            yield cls(index, tuple(groups[key]))

    def apply(self, exchange: Exchange) -> HttpResponse | None:
        """Apply every change to the matching answer.

        Returns:
            The edited answer or None if the changes no longer fit.
        """
        first = self.changes[0]
        faults = ResponseFaults(first.operation, exchange)
        response = exchange.response
        if first == faults.status:
            status = faults.changed_status(response.status)
            return replace(response, status=status.value, reason=status.phrase)
        if first.change == "empty body":
            if Call.plain(response.body.data) and not JsonDocument.read(exchange):
                headers = response.headers.without(
                    "content-encoding", "content-length", "etag", "content-md5", "digest"
                )
                return replace(response, body=Body(), headers=headers)
            return None
        wanted = set(self.changes)
        document = JsonDocument.read(exchange)
        if not document:
            return None
        matches = [candidate for candidate in faults.candidates(document) if candidate.family in wanted]
        if {c.family for c in matches} != wanted:
            return None
        if first.change == "missing field" and len(wanted) > 1:
            # Removing the first member takes the following comma. Remove later siblings first.
            later = [c for c in matches if document.text[c.location.member_start] == ","]
            if later:
                response, _ = document.rewrite(response, later)
                document = JsonDocument.read(replace(exchange, response=response))
                if not document:
                    return None
                matches = [c for c in faults.candidates(document) if c.family in wanted]
        return document.rewrite(response, matches)[0] if matches else response


class Replay(Proxy):
    """Match one test at a time on a private HTTP port. Never forward a mismatched request."""

    def __init__(self, upstream: Address | None = None) -> None:
        """Use the recording unless a live service is requested."""
        super().__init__(Address("127.0.0.1", 0))
        self.upstream = upstream
        self.lock = Lock()
        self.calls: list[Call] = []
        self.probe: Probe | None = None
        self.reset()

    @property
    def address(self) -> Address:
        """Where the runner can reach the replay service."""
        return Address(self._listen.host, self.port)

    def reset(self) -> None:
        """Return to the first request."""
        with self.lock:
            self.log.take()
            self.index = 0
            self.diverged = False

    def _make_server(self) -> _ProxyServer:
        replay = self

        class ReplayServer(_ProxyServer):
            @property
            def buffer_response(self) -> bool:
                """Wait for the probe to edit the answer before sending it."""
                return True

        class Handler(_ForwardingHandler):
            def _send_upstream(self, request: HttpRequest, *, extra: bool = False) -> HttpResponse:
                with replay.lock:
                    if replay.index < len(replay.calls) and not replay.diverged:
                        call = replay.calls[replay.index]
                        if replay._matches(call, request):
                            answer = (
                                super()._send_upstream(request, extra=extra)
                                if replay.upstream
                                else replay._answer(call)
                            )
                            if answer.status == call.status:
                                if replay.probe and replay.probe.index == replay.index:
                                    answer = replay.probe.apply(Exchange(request, answer))
                                if answer is not None:
                                    replay.index += 1
                                    return answer
                    replay.diverged = True
                    return HttpResponse(502, "Replay diverged", Headers(), Body())

        server = ReplayServer(self._listen, self.upstream or self._listen, self.log, 60)
        server.RequestHandlerClass = Handler
        return server

    @staticmethod
    def _matches(call: Call, request: HttpRequest) -> bool:
        def parts(target: str) -> tuple[str, list[str]]:
            # Only an absolute HTTP URL has a host. A path can start with two slashes.
            origin = _ForwardingHandler._origin_form(target)
            path, _, query = origin.partition("#")[0].partition("?")
            return path, sorted(query.split("&"))

        return (
            request.method == call.method
            and parts(call.target) == parts(request.target)
            and Call.plain(request.body.data) == Call.plain(call.request_body)
        )

    @staticmethod
    def _answer(call: Call) -> HttpResponse:
        response = call.exchange.response
        kind = (
            "application/json"
            if call.answer_json is not None or response.body.data.strip() == b"null"
            else "text/plain"
        )
        status = HTTPStatus(response.status).phrase if response.status in HTTPStatus else ""
        return replace(response, reason=status, headers=Headers((("Content-Type", kind),)))
