import base64
import http.client
import json
import socket
import threading
from collections.abc import Generator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.suite.watch import Watch


class _Echo(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        assert "Proxy-Authorization" not in self.headers
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Port", str(self.connection.getsockname()[1]))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@contextmanager
def _api(host: str = "127.0.0.1") -> Generator[int, None, None]:
    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in host else socket.AF_INET

    try:
        server = Server((host, 0), _Echo)
    except OSError:
        if ":" in host:
            pytest.skip("IPv6 loopback is unavailable")
        raise
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def test_one_connection_routes_by_absolute_address_and_keeps_body_bytes(tmp_path: Path) -> None:
    data = bytes(range(256))
    with _api() as first, _api() as second, Watch(Address("127.0.0.1", 0), None, tmp_path) as watch:
        client = http.client.HTTPConnection("127.0.0.1", watch.port, timeout=3)
        try:
            for host, port in [("localhost", first), ("127.0.0.1", second)]:
                client.request("POST", f"http://{host}:{port}/v1/items?x=1", data, {"Proxy-Authorization": "unused"})
                answer = client.getresponse()
                assert answer.getheader("X-Port") == str(port)
                assert answer.read() == data
        finally:
            client.close()
    rows = [json.loads(line) for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    assert [row["target"] for row in rows] == ["/v1/items?x=1"] * 2
    for row in rows:
        assert base64.b64decode(row["request_body"]) == base64.b64decode(row["answer_body"]) == data


def test_local_connect_pins_one_destination(tmp_path: Path) -> None:
    with _api() as first, _api() as second, Watch(Address("127.0.0.1", 0), None, tmp_path) as watch:
        client = http.client.HTTPConnection("127.0.0.1", watch.port, timeout=3)
        client.set_tunnel("localhost", first)
        try:
            client.request("POST", "/ok", b"body")
            answer = client.getresponse()
            assert answer.getheader("X-Port") == str(first)
            assert answer.read() == b"body"
            client.request("POST", f"http://127.0.0.1:{second}/wrong", b"wrong")
            assert client.getresponse().status == 403
        finally:
            client.close()


def test_ipv6_listener_and_target(tmp_path: Path) -> None:
    with _api("::1") as port, Watch(Address("::1", 0), None, tmp_path) as watch:
        client = http.client.HTTPConnection("::1", watch.port, timeout=3)
        try:
            client.request("POST", f"http://[::1]:{port}/v6", b"ok")
            assert client.getresponse().read() == b"ok"
            client.request("POST", f"http://[0:0:0:0:0:0:0:1]:{watch.port}/loop", b"no")
            assert client.getresponse().status == 403
        finally:
            client.close()


def test_refused_destinations_never_use_dns_or_connect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    resolve = socket.getaddrinfo
    connect = socket.socket.connect
    names: list[str] = []

    def lookup(host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        if host == "remote.example":
            names.append(host)
            return resolve("192.0.2.1", port, *args, **kwargs)
        assert host == "127.0.0.1"
        return resolve(host, port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    with Watch(Address("127.0.0.1", 0), None, tmp_path) as watch:

        def guarded_connect(client: socket.socket, address: tuple[str, int]) -> None:
            assert address == ("127.0.0.1", watch.port)
            connect(client, address)

        monkeypatch.setattr(socket.socket, "connect", guarded_connect)
        refused = [
            "GET http://remote.example:80/a",
            "GET http://192.0.2.1/a",
            "GET http://localhost@remote.example:80/a",
            "GET http://[::ffff:127.0.0.1]/a",
            "GET http://[::1%25zone]/a",
            "GET http://[invalid/a",
            "GET https://localhost/a",
            "GET /origin",
            "CONNECT remote.example:80",
            "CONNECT 192.0.2.1:80",
            f"CONNECT localhost:{watch.port}",
            f"GET http://127.0.0.1:{watch.port}/loop",
        ]
        for target in refused:
            with socket.create_connection(("127.0.0.1", watch.port), timeout=3) as client:
                client.sendall(f"{target} HTTP/1.1\r\nConnection: close\r\n\r\n".encode())
                assert client.recv(256).startswith(b"HTTP/1.1 403")
    assert not names
    errors = [json.loads(line)["error"] for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    assert len(errors) == len(refused)
    assert all("any-local refused" in error for error in errors)
    assert "proxy itself" in errors[-1]


def test_localhost_has_no_dns_dependency_and_other_loopback_literals_are_allowed() -> None:
    assert Address("LOCALHOST", 80).loopback() == Address("127.0.0.1", 80)
    assert Address("127.23.45.67", 80).loopback() == Address("127.23.45.67", 80)


def test_host_must_agree_with_the_local_destination(tmp_path: Path) -> None:
    with _api() as port, Watch(Address("localhost", 0), None, tmp_path) as watch:
        client = http.client.HTTPConnection("127.0.0.1", watch.port, timeout=3)
        try:
            client.request("POST", f"http://localhost:{port}/a", b"no", {"Host": f"127.0.0.2:{port}"})
            assert client.getresponse().status == 403
        finally:
            client.close()


@pytest.mark.parametrize("listen", ["0.0.0.0:0", "[::]:0", "remote.example:0", "192.0.2.1:0"])
def test_any_local_requires_loopback_listener(listen: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["watch", "--listen", listen, "--upstream", "any-local", "--out", str(tmp_path)])
    assert "loopback" in capsys.readouterr().err
    assert not (tmp_path / "exchanges.jsonl").exists()


def test_any_local_only_applies_to_the_single_upstream(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        cli.main(["watch", "--service", "books", "0", "any-local", "--out", str(tmp_path)])
    assert not (tmp_path / "exchanges.jsonl").exists()


def test_loopback_workers_keep_distinct_labels(tmp_path: Path) -> None:
    with _api() as port, Watch(Address("127.0.0.1", 0), None, tmp_path, workers=1) as watch:
        for url in watch.urls:
            client = http.client.HTTPConnection(url.removeprefix("http://"), timeout=3)
            try:
                client.request("POST", f"http://127.0.0.1:{port}/books", b"data")
                assert client.getresponse().read() == b"data"
            finally:
                client.close()
    rows = [json.loads(line) for line in (tmp_path / "exchanges.jsonl").read_text().splitlines()]
    assert [row["worker"] for row in rows] == ["main", "gw0"]
