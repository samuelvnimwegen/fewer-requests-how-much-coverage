import gzip
import http.client
import json
import ssl
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.record.tls import CertificateAuthority
from lesstests.record.upstream import HttpsUpstream
from lesstests.suite.watch import EXCHANGES, Watch

LOCAL = Address("127.0.0.1", 0)


class Api(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        assert isinstance(self.connection, ssl.SSLSocket)
        self.send_response(201)
        self.send_header("X-Protocol", self.connection.selected_alpn_protocol() or "missing")
        self.send_header("X-Host", ",".join(self.headers.get_all("Host", [])))
        self.send_header("X-Path", self.path)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        body = b""
        self.send_response(302 if self.path == "/redirect" else 200)
        if self.path == "/redirect":
            self.send_header("Location", f"https://{self.headers['Host']}/pets?private")
        if self.path == "/cookies":
            self.send_header("Set-Cookie", "a=private; HttpOnly; sECure")
            self.send_header("Set-Cookie", "b=private; DOMAIN=localhost; Path=/")
        if self.path == "/link":
            self.send_header("Link", "<//LOCALHOST/path?private>; rel=next")
        if self.path == "/body":
            self.send_header("Content-Encoding", "gzip")
            body = gzip.compress(b'{"next":"https:\\/\\/localhost:8443\\/pets?private"}')
        if self.path == "/ok":
            self.send_header("Set-Cookie", "secure=private; Path=/")
            self.send_header("Location", "/pets")
            body = b"https://localhost.other.invalid/path"
        if self.path == "/encoded":
            self.send_header("Content-Encoding", "gzip")
            body = b"bad encoding"
        if self.path == "/h2":
            self.send_header("Upgrade", "h2")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def api(tmp_path: Path) -> Iterator[tuple[str, Path, list[str | None]]]:
    ca = CertificateAuthority.load_or_create(tmp_path / "ca")
    context = ca.server_context("localhost")
    context.set_alpn_protocols(["h2", "http/1.1"])
    names = []
    context.set_servername_callback(lambda sock, name, ctx: names.append(name))
    with ThreadingHTTPServer((LOCAL.host, 0), Api) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield f"https://localhost:{server.server_port}", ca.ca_pem, names
        finally:
            server.shutdown()
            thread.join()


def test_https_uses_verified_sni_and_host_and_preserves_the_local_request(
    api: tuple[str, Path, list[str | None]], tmp_path: Path
) -> None:
    url, ca, names = api
    target = "/pets/%2F?color=black&color=red"
    with Watch(LOCAL, HttpsUpstream(url + "/v%201/base/", ca), tmp_path) as watch:
        client = http.client.HTTPConnection(LOCAL.host, watch.port, timeout=5)
        client.request("POST", target, body=b"payload", headers={"Host": "wrong.invalid"})
        answer = client.getresponse()
        assert answer.status == 201
        assert answer.read() == b"payload"
        assert answer.getheader("X-Path") == "/v%201/base" + target
        assert answer.getheader("X-Host") == url.removeprefix("https://")
        assert answer.getheader("X-Protocol") == "http/1.1"
        client.close()
    assert names == ["localhost"]
    assert json.loads((tmp_path / EXCHANGES).read_text())["target"] == target


@pytest.mark.parametrize("wrong_host", [True, False])
def test_https_rejects_bad_certificates(
    api: tuple[str, Path, list[str | None]], tmp_path: Path, wrong_host: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    url, ca, _ = api
    upstream = HttpsUpstream(url.replace("localhost", LOCAL.host), ca) if wrong_host else HttpsUpstream(url)
    with Watch(LOCAL, upstream, tmp_path) as watch:
        client = http.client.HTTPConnection(LOCAL.host, watch.port, timeout=5)
        client.request("GET", "/")
        assert client.getresponse().status == 502
        client.close()
    assert "CERTIFICATE_VERIFY_FAILED" in json.loads((tmp_path / EXCHANGES).read_text())["error"]
    assert "--upstream-ca" in capsys.readouterr().err


def test_warns_about_bypasses_and_cookies_without_rewriting_or_printing_values(
    api: tuple[str, Path, list[str | None]], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    url, ca, _ = api
    with Watch(LOCAL, HttpsUpstream(url, ca), tmp_path) as watch:
        client = http.client.HTTPConnection(LOCAL.host, watch.port, timeout=5)
        for target in ("ok", "redirect", "cookies", "link", "body", "encoded", "h2"):
            client.request("GET", f"/{target}")
            answer = client.getresponse()
            body = answer.read()
            warnings = capsys.readouterr().err
            assert "private" not in warnings
            match target:
                case "ok":
                    assert not warnings
                case "redirect":
                    assert answer.status == 302
                    assert answer.getheader("Location") == f"{url}/pets?private"
                    assert "redirect" in warnings
                case "cookies":
                    assert len([k for k, _ in answer.getheaders() if k == "Set-Cookie"]) == 2
                    assert "Secure" in warnings and "Domain" in warnings
                case "link":
                    assert "Link" in warnings
                case "body":
                    assert b"private" in gzip.decompress(body)
                    assert "body" in warnings
                case "encoded":
                    assert body == b"bad encoding"
                    assert "Could not check" in warnings
                case "h2":
                    assert "HTTP/1.1" in warnings
        client.close()


@pytest.mark.parametrize(
    "address",
    [
        "https://",
        "https://localhost:0",
        "https://localhost:65536",
        "https://localhost:bad",
        "https://a..b",
        "https://.",
        "https://" + "a" * 64 + ".invalid",
        "https://localhost:",
        "https://name@localhost",
        "https://localhost/path?x",
        "https://localhost/#",
        "https://localhost/path with space",
        "https://localhost\n/a",
        "https://[::1]suffix/",
        "https://a\\b",
    ],
)
def test_invalid_https_urls_stop_before_recording(address: str) -> None:
    with pytest.raises(ValueError):
        HttpsUpstream(address)


def test_https_authority_and_default_port() -> None:
    assert HttpsUpstream("https://[::1]:9443").authority == "[::1]:9443"
    upstream = HttpsUpstream("https://example.invalid/")
    assert upstream.port == 443
    assert upstream.authority == "example.invalid"


def test_rejects_ca_for_plain_http_and_missing_ca_path(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["watch", "--listen", "0", "--out", str(tmp_path), "--upstream-ca", str(tmp_path / "missing.pem")]
    for upstream, problem in (("8000", "HTTPS"), ("https://localhost", "missing.pem")):
        with pytest.raises(SystemExit):
            cli.main([*args, "--upstream", upstream])
        assert problem in capsys.readouterr().err
    assert not (tmp_path / EXCHANGES).exists()


def test_named_https_service_uses_the_shared_ca_and_keeps_raw_targets(
    api: tuple[str, Path, list[str | None]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from urllib.request import urlopen

    url, ca, names = api

    def serve(watch: Watch, ready: object) -> None:
        with watch, urlopen(watch.service_urls["tls"] + "/a%2Fb?q=1", data=b"body") as response:
            assert response.headers["X-Path"] == "/base/a%2Fb?q=1"

    monkeypatch.setattr(Watch, "serve", serve)
    cli.main(
        [
            "watch",
            "--out",
            str(tmp_path),
            "--service",
            "local",
            "0",
            "1",
            "--service",
            "tls",
            "0",
            url + "/base",
            "--upstream-ca",
            str(ca),
        ]
    )
    assert names == ["localhost"]
    rows = [json.loads(line) for line in (tmp_path / EXCHANGES).read_text().splitlines()]
    assert [(row["service"], row["target"]) for row in rows if "target" in row] == [("tls", "/a%2Fb?q=1")]
