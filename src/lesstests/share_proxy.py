"""Replay a planned prefix on a local recording proxy."""

from dataclasses import replace
from threading import Lock
from urllib.parse import urlsplit

from lesstests.http.exchange import Exchange
from lesstests.record.proxy import RecordingProxy, _ForwardingHandler


class PrefixCache:
    """Hold responses within one tree and check each planned hit against the live request."""

    def __init__(self):
        """Start with an empty tree."""
        self.lock = Lock()
        self.entries = {}
        self.forwarded = 0
        self.live = []
        self.hits = 0
        self.path = iter(())
        self.mismatches = 0

    def begin_tree(self):
        """Discard the old tree's live answers."""
        with self.lock:
            self.entries.clear()
            self.path = iter(())

    def restart(self):
        """Forget every answer and count, such as those of an untimed warm up request."""
        with self.lock:
            self.entries.clear()
            self.path = iter(())
            self.forwarded = 0
            self.hits = 0
            self.mismatches = 0
            self.live = []

    def begin_test(self, nodes):
        """Supply prefix positions for one invocation."""
        with self.lock:
            self.path = iter(nodes)
            self.live = []

    def answer(self, request, forward):
        """Fetch the response once per node when the live requests match exactly.

        Returns:
            The response to hand to the original test.
        """
        with self.lock:
            node = next(self.path, None)
            if node in self.entries:
                prior, response = self.entries[node]
                if request == prior:
                    self.hits += 1
                    return response
                self.mismatches += 1
                self.path = iter(())
                node = None
            self.forwarded += 1
            response = forward(request)
            self.live.append(Exchange(request, response))
            if node is not None:
                self.entries[node] = request, response
            return response


class _SharingHandler(_ForwardingHandler):
    def _request(self, body):
        request = super()._request(body)
        parts = urlsplit(request.target)
        if parts.scheme and parts.netloc:
            target = parts.path or "/"
            return replace(request, target=target + ("?" + parts.query if parts.query else ""))
        return request

    def _send_upstream(self, request):
        return self.server.cache.answer(request, super()._send_upstream)


class SharingProxy(RecordingProxy):
    """Use a fresh cache per tree and keep a complete client side exchange log."""

    def __init__(self, listen, upstream, timeout):
        """Create a local reverse proxy with a checked response cache."""
        super().__init__(listen, upstream, timeout)
        self.cache = PrefixCache()

    def _make_server(self):
        server = super()._make_server()
        server.RequestHandlerClass = _SharingHandler
        server.cache = self.cache
        return server
