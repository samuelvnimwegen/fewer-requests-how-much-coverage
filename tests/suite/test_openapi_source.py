import json
import stat
import sys
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording

DOC = b'{"openapi":"3.1.0", "paths":{"/pets/{name}":{"get":{"responses":{"200":{}}}}}}\r\n'


@pytest.fixture
def local(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, list[str]]]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    requests = []

    class Server(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            requests.append(self.path)
            self.send_response({"/redirect": 302, "/missing.json": 404}.get(self.path, 200))
            if self.path == "/partial":
                self.send_header("Content-Length", str(len(DOC) + 10))
            if self.path == "/chunked":
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(f"{len(DOC):x}\r\n".encode() + DOC + b"\r\n")
                return
            if self.path == "/redirect":
                self.send_header("Location", "/openapi.json")
            self.end_headers()
            self.wfile.write(DOC if self.path != "/broken" else b"invalid")

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", requests
        finally:
            server.shutdown()
            thread.join()


def test_fetch_once_for_reduce_gaps_and_why(local: tuple[str, list[str]], capsys: pytest.CaptureFixture[str]) -> None:
    url, requests = local
    tests = ["alice", "bob"]
    calls = [Call(test, "GET", "/pets/" + test, 200) for test in tests]
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(Path("suite.jsonl"))
    args = ["--recording", "suite.jsonl", "--openapi", url + "/openapi.json"]
    cli.main(["reduce", *args, "--out", "pick"])
    assert len(Path("pick/cover.txt").read_text().splitlines()) == 1
    (snapshot,) = Path().glob("*openapi*.json")
    assert snapshot.read_bytes() == DOC
    assert stat.S_IMODE(snapshot.stat().st_mode) == 0o600
    assert str(snapshot) in capsys.readouterr().out
    cli.main(["why", "alice", "--pick", "pick", *args])
    cli.main(["gaps", *args])
    assert Path("gaps.json").is_file()
    assert requests == ["/openapi.json"]
    assert str(snapshot) in capsys.readouterr().out


def test_upstream_path_fetched_before_suite(local: tuple[str, list[str]]) -> None:
    url, requests = local
    Path("test_api.py").write_text("""
import http.client
import os
from pathlib import Path
def test_api():
    assert list(Path("run").glob("*openapi*.json"))
    c = http.client.HTTPConnection("127.0.0.1", int(os.environ["API_PORT"]))
    c.request("GET", "/pets/alice")
    assert c.getresponse().read()
""")
    cli.main(
        [
            "auto",
            "--upstream",
            url.split(":")[-1],
            "--out",
            "run",
            "--openapi",
            "/openapi.json",
            "--",
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "test_api.py",
        ]
    )
    assert requests == ["/openapi.json", "/pets/alice"]
    assert json.loads(Path("run/pick/reduction.json").read_text())["routes"]["openapi"] == 1


@pytest.mark.parametrize("endpoint", ["/redirect", "/broken", "/large", "/partial", "/chunked"])
def test_failed_fetch_stops_before_suite(
    local: tuple[str, list[str]], endpoint: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from lesstests.suite import openapi

    url, requests = local
    if endpoint == "/large":
        monkeypatch.setattr(openapi, "MAX_DESCRIPTION", len(DOC) - 1)
    with pytest.raises(SystemExit) as error:
        cli.main(
            [
                "auto",
                "--upstream",
                url.split(":")[-1],
                "--out",
                "run",
                "--openapi",
                url + endpoint,
                "--",
                sys.executable,
                "-c",
                "open('ran', 'w').close()",
            ]
        )
    assert error.value.code == 2 and "--openapi" in capsys.readouterr().err
    assert requests == [endpoint]
    assert not Path("ran").exists() and not list(Path("run").glob("*openapi*"))


@pytest.mark.parametrize(
    "url",
    [
        "http://192.0.2.1/api",
        "http://example.org/",
        "http://name@127.0.0.1/api",
        "file:///tmp/api",
        "http://127.0.0.1:0/api",
        "//example.org/api",
    ],
)
def test_only_loopback_without_credentials(tmp_path: Path, url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    from lesstests.suite.openapi import OpenApiRoutes

    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: pytest.fail("unexpected DNS lookup"))
    with pytest.raises(ValueError, match="--openapi"):
        OpenApiRoutes.source(url, tmp_path / "suite.jsonl")


def test_bad_upstream_and_empty_option_never_fall_back(tmp_path: Path) -> None:
    from lesstests.record.proxy import Address
    from lesstests.suite.openapi import OpenApiRoutes

    recording = tmp_path / "suite.jsonl"
    remote = Address("192.0.2.1", 8000)
    with pytest.raises(ValueError, match="loopback"):
        OpenApiRoutes.source("/openapi.json", recording, remote)
    with pytest.raises(ValueError, match="--openapi"):
        OpenApiRoutes.source("", recording)
    spec = tmp_path / "existing.json"
    spec.write_bytes(DOC)
    assert OpenApiRoutes.source(str(spec), recording, remote) == spec


def test_missing_file_and_endpoint_are_both_reported(local: tuple[str, list[str]]) -> None:
    from lesstests.record.proxy import Address
    from lesstests.suite.openapi import OpenApiRoutes

    url, _ = local
    with pytest.raises(ValueError, match="file.*404"):
        OpenApiRoutes.source("/missing.json", Path("suite.jsonl"), Address("127.0.0.1", int(url.split(":")[-1])))


def test_refuse_symlink_before_fetch(local: tuple[str, list[str]]) -> None:
    from lesstests.suite.openapi import OpenApiRoutes

    url, calls = local
    spec = OpenApiRoutes.source(url, Path("suite.jsonl"))
    spec.unlink()
    spec.symlink_to("missing")
    with pytest.raises(ValueError, match="symlink"):
        OpenApiRoutes.source(url, Path("suite.jsonl"))
    assert calls == ["/"] and spec.is_symlink() and not Path("missing").exists()


def test_write_failure_removes_only_new_snapshot(local: tuple[str, list[str]], monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.privacy import private_file
    from lesstests.suite import openapi

    def broken(path: Path, *, exclusive: bool):
        assert exclusive
        stream = private_file(path, exclusive=exclusive)
        stream.close()
        return stream

    monkeypatch.setattr(openapi, "private_file", broken)
    with pytest.raises(ValueError, match="closed"):
        openapi.OpenApiRoutes.source(local[0], Path("suite.jsonl"))
    assert not list(Path().glob("*openapi*"))
