import gzip
import http.client
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lesstests.record.proxy import Address
from lesstests.suite.watch import Watch


class _Api(BaseHTTPRequestHandler):
    answer: tuple[tuple[str, str], bytes] = (("X-None", ""), b"")

    def do_GET(self) -> None:  # noqa: N802
        (name, value), body = self.answer
        self.send_response(200)
        self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def api() -> Iterator[Address]:
    with ThreadingHTTPServer(("127.0.0.1", 0), _Api) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        yield Address("127.0.0.1", server.server_port)
        server.shutdown()
        thread.join()


NONE = ("X-None", "")


@pytest.mark.parametrize(
    ("header", "body", "named"),
    [
        (("Location", "http://localhost:PORT/pets?private"), "", "Location"),
        (("Location", "http://127.0.0.1:PORT"), "", "Location"),
        (("Link", "<http://[::1]:PORT/pets?page=2>; rel=next"), "", "Link"),
        (NONE, '{"next": "http:\\/\\/localhost:PORT\\/pets?private"}', "body"),
        (("Content-Encoding", "gzip"), '{"next": "http://localhost:PORT/pets?private"}', "body"),
        (("Location", "/pets"), '{"port": ":PORT"}', None),
        (("Location", "http://example.org:PORT/pets"), "", None),
        (("Location", "http://localhost:PORT1/pets"), "http://localhost/ http://localhost:PORT1/", None),
        (("Content-Encoding", "gzip"), "", None),
    ],
)
def test_watch_warns_once_about_links_around_the_proxy(
    api: Address,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    header: tuple[str, str],
    body: str,
    named: str | None,
) -> None:
    """Requirement: A test that follows a link to the real address leaves the recording in silence without this."""
    name, value = header
    data = body.replace("PORT", str(api.port)).encode()
    if name == "Content-Encoding" and data:
        data = gzip.compress(data)
    monkeypatch.setattr(_Api, "answer", ((name, value.replace("PORT", str(api.port))), data))
    with Watch(Address("127.0.0.1", 0), api, tmp_path) as watch:
        client = http.client.HTTPConnection("127.0.0.1", watch.port, timeout=5)
        for _ in range(2):
            client.request("GET", "/")
            answer = client.getresponse()
            assert answer.read() == data
            client.close()
    found = capsys.readouterr().err
    assert found.count("skips the proxy") == (named is not None)
    assert named is None or named in found
    assert "private" not in found


def test_a_client_with_a_proxy_setting_gets_no_warning(
    api: Address, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_Api, "answer", (("Location", f"http://localhost:{api.port}/pets"), b""))
    with Watch(Address("127.0.0.1", 0), api, tmp_path) as watch:
        client = http.client.HTTPConnection("127.0.0.1", watch.port, timeout=5)
        client.request("GET", f"http://localhost:{api.port}/")
        client.getresponse().read()
        client.close()
    assert "skips the proxy" not in capsys.readouterr().err
