import http.client
import socket
import ssl
import struct
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from lesstests.api_traffic.api_specification import ApiDescription, Operation
from lesstests.faults.fault_injector import ProxyFault
from lesstests.faults.fault_types import FaultFamily
from lesstests.record.proxy import Address, InterceptingProxy, RecordingProxy, _TunnelHandler
from lesstests.record.tls import CertificateAuthority
from lesstests.wire.plan import Change, Edit, Place, WirePlan
from lesstests.wire.session import WireSession


class EchoHandler(BaseHTTPRequestHandler):
    """Answers every request with its method, path and body, the way a tiny service would."""

    protocol_version = "HTTP/1.1"

    def _echo(self) -> None:
        if self.path == "/cut":
            self._cut_off()
            return
        body = b""
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            while size := int(self.rfile.readline().strip(), 16):
                body += self.rfile.read(size)
                self.rfile.readline()
            while self.rfile.readline().strip():
                pass
        elif length := int(self.headers.get("Content-Length") or 0):
            body = self.rfile.read(length)
        answer = f"{self.command} {self.path} {body.decode()}".encode()
        self.send_response(201 if self.command == "POST" else 200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def _cut_off(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "10")
        self.end_headers()
        self.wfile.write(b"abc")
        self.close_connection = True

    do_GET = do_POST = do_DELETE = _echo  # noqa: N815

    def do_HEAD(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", "42")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def upstream() -> Iterator[Address]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield Address("127.0.0.1", server.server_address[1])
    server.shutdown()
    server.server_close()


def _call(port: int, method: str, target: str, body: bytes | None = None, chunked: bool = False) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        if chunked and body is not None:
            connection.request(method, target, body=iter([body[:3], body[3:]]), encode_chunked=True)
        else:
            connection.request(method, target, body=body)
        answer = connection.getresponse()
        return answer.status, answer.read()
    finally:
        connection.close()


def _raw(port: int, data: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=30) as client:
        client.sendall(data)
        answer = b""
        while chunk := client.recv(4096):
            answer += chunk
    return answer


def test_plain_connect_keeps_the_fixed_upstream_and_records_only_inner_requests(upstream: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy, socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        other.setblocking(False)
        destination = f"127.0.0.1:{other.getsockname()[1]}"
        # Send everything at once so the request after CONNECT can already be buffered.
        answer = _raw(
            proxy.port,
            (
                f"CONNECT {destination} HTTP/1.1\r\nHost: {destination}\r\n\r\n"
                f"GET http://{destination}/a?q=1 HTTP/1.1\r\nHost: {destination}\r\n\r\n"
                f"POST /b HTTP/1.1\r\nHost: {destination}\r\nContent-Length: 3\r\nConnection: close\r\n\r\ncat"
            ).encode(),
        )
        assert answer.startswith(b"HTTP/1.1 200 Connection Established\r\n\r\nHTTP/1.1 200")
        assert b"GET /a?q=1 " in answer
        assert answer.endswith(b"POST /b cat")
        with pytest.raises(BlockingIOError):
            other.accept()
        exchanges, errors = proxy.log.take()
    assert errors == []
    assert [row.request.target for row in exchanges] == ["/a?q=1", "/b"]


@pytest.mark.parametrize(
    "payload",
    [
        b"host HTTP/1.1",
        b"host:0 HTTP/1.1",
        b"host:65536 HTTP/1.1",
        b"host:80/path HTTP/1.1",
        b"host:80 HTTP/1.1\r\nContent-Length: 1",
        b"host:80 HTTP/1.1\r\nTransfer-Encoding: chunked",
        b"host:80 HTTP/1.1\r\n\r\nCONNECT x:2 HTTP/1.1",
    ],
)
def test_plain_connect_rejects_bad_authorities_bodies_and_nested_tunnels(upstream: Address, payload: bytes) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        answer = _raw(proxy.port, b"CONNECT " + payload + b"\r\n\r\n")
        assert b"HTTP/1.1 400" in answer
        assert proxy.log.take() == ([], [])


def test_ipv6_listener_and_upstream_use_the_same_address_family() -> None:
    class Ipv6Api(ThreadingHTTPServer):
        address_family = socket.AF_INET6

    try:
        server = Ipv6Api(("::1", 0), EchoHandler)
    except OSError:
        pytest.skip("IPv6 loopback is unavailable")
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            with RecordingProxy(Address("::1", 0), Address("::1", server.server_port)) as proxy:
                connection = http.client.HTTPConnection("::1", proxy.port, timeout=30)
                try:
                    connection.request("GET", "/ipv6")
                    assert connection.getresponse().read() == b"GET /ipv6 "
                finally:
                    connection.close()
                assert proxy.log.take()[0][0].request.headers.get("Host") == f"[::1]:{proxy.port}"
        finally:
            server.shutdown()
            thread.join()


def test_proxy_passes_requests_on_and_records_them(upstream: Address) -> None:
    before = time.time_ns()
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        assert _call(proxy.port, "GET", "/v2/pet/findByStatus?status=sold") == (
            200,
            b"GET /v2/pet/findByStatus?status=sold ",
        )
        assert _call(proxy.port, "POST", "/v2/pet", b'{"id": 1}') == (201, b'POST /v2/pet {"id": 1}')
        exchanges, errors = proxy.log.take()
    assert errors == []
    assert [(e.request.method, e.request.target, e.response.status) for e in exchanges] == [
        ("GET", "/v2/pet/findByStatus?status=sold", 200),
        ("POST", "/v2/pet", 201),
    ]
    assert exchanges[1].request.body.data == b'{"id": 1}'
    assert exchanges[1].response.headers.get("Content-Type") == "text/plain"
    times = [exchange.sent_ns or 0 for exchange in exchanges]
    assert before <= times[0] <= times[1] <= time.time_ns()


def test_proxy_sends_armed_status_once(upstream: Address) -> None:
    """Requirement: A client receives the armed fault once through the recording proxy."""
    api = ApiDescription([Operation("GET", "/echo", frozenset())], [])
    fault = ProxyFault(api, FaultFamily("GET /echo", None, 200, (), "status"))
    with RecordingProxy(Address("127.0.0.1", 0), upstream, fault=fault) as proxy:
        assert _call(proxy.port, "GET", "/echo") == (400, b"GET /echo ")
        assert _call(proxy.port, "GET", "/echo") == (200, b"GET /echo ")
        exchanges, errors = proxy.log.take()
    assert not errors
    assert [item.response.status for item in exchanges] == [400, 200]
    assert fault.hit and fault.hit.exchange.response.status == 200


def test_proxy_reads_chunked_request_bodies(upstream: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        assert _call(proxy.port, "POST", "/v2/pet", b"abcdef", chunked=True) == (201, b"POST /v2/pet abcdef")
        exchanges, _ = proxy.log.take()
    assert exchanges[0].request.body.data == b"abcdef"


def test_take_empties_the_log(upstream: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        _call(proxy.port, "GET", "/a")
        assert len(proxy.log.take()[0]) == 1
        assert proxy.log.take() == ([], [])


def test_unreachable_service_gives_502_and_an_error_not_an_exchange(refused_port: int) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), Address("127.0.0.1", refused_port)) as proxy:
        status, _ = _call(proxy.port, "GET", "/v2/pet/1")
        exchanges, errors = proxy.log.take()
    assert status == 502
    assert exchanges == []
    assert len(errors) == 1


def test_answers_keep_the_upstream_headers_once_and_head_keeps_its_length(upstream: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        connection = http.client.HTTPConnection("127.0.0.1", proxy.port, timeout=30)
        try:
            connection.request("GET", "/a")
            got = connection.getresponse()
            got.read()
            names = [name.lower() for name, _ in got.getheaders()]
            connection.request("HEAD", "/a")
            head = connection.getresponse()
            head.read()
        finally:
            connection.close()
    assert names.count("server") == 1
    assert names.count("date") == 1
    assert head.getheader("Content-Length") == "42"


def test_padded_chunked_header_keeps_the_body(upstream: Address) -> None:
    raw = b"POST /save HTTP/1.1\r\nConnection: close\r\nTransfer-Encoding: Chunked \t\r\n\r\n3\r\nabc\r\n0\r\n\r\n"
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        assert _raw(proxy.port, raw).endswith(b"POST /save abc")


def test_chunk_trailers_do_not_break_the_next_request(upstream: Address) -> None:
    raw = (
        b"POST /v2/pet HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n"
        b"3\r\nabc\r\n0\r\nX-One: 1\r\nX-Two: 2\r\n\r\n"
        b"GET /a HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
    )
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        answer = _raw(proxy.port, raw)
        exchanges, _ = proxy.log.take()
    assert [(e.request.method, e.request.target) for e in exchanges] == [("POST", "/v2/pet"), ("GET", "/a")]
    assert exchanges[0].request.body.data == b"abc"
    assert answer.count(b"HTTP/1.1 ") == 2


def test_answer_cut_off_by_the_service_gives_502_and_an_error(upstream: Address) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        status, _ = _call(proxy.port, "GET", "/cut")
        exchanges, errors = proxy.log.take()
    assert status == 502
    assert exchanges == []
    assert len(errors) == 1
    assert errors[0].startswith("GET /cut")


def test_unreadable_request_body_gives_400_and_an_error(upstream: Address) -> None:
    raw = b"POST /x HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\nabc\r\n"
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        answer = _raw(proxy.port, raw)
        exchanges, errors = proxy.log.take()
    assert answer.startswith(b"HTTP/1.1 400")
    assert exchanges == []
    assert len(errors) == 1
    assert "unreadable request body" in errors[0]


class TlsEchoHandler(BaseHTTPRequestHandler):
    """Answers with the method, target, body and the Host and Authorization it got, and sets a cookie."""

    protocol_version = "HTTP/1.1"

    def _echo(self) -> None:
        if (self.headers.get("Transfer-Encoding") or "").lower() == "chunked":
            body = b""
            while size := int(self.rfile.readline().strip(), 16):
                body += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
        else:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
        answer = (
            f"{self.command} {self.path} {body.decode()} host={self.headers.get('Host')} "
            f"auth={self.headers.get('Authorization')}"
        ).encode()
        self.send_response(201 if self.command == "POST" else 200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Set-Cookie", "session=abc")
        if self.path == "/last":
            self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = _echo  # noqa: N815

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def authorities(tmp_path: Path) -> tuple[CertificateAuthority, CertificateAuthority]:
    """The proxy's CA and a second CA that plays the public one the real API uses."""
    return (
        CertificateAuthority.load_or_create(tmp_path / "proxy-ca"),
        CertificateAuthority.load_or_create(tmp_path / "public-ca"),
    )


def _tls_server(authority: CertificateAuthority, host: str) -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), TlsEchoHandler)
    server.socket = authority.server_context(host).wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def api_port(authorities: tuple[CertificateAuthority, CertificateAuthority]) -> Iterator[int]:
    yield from _tls_server(authorities[1], "localhost")


@pytest.fixture
def token_port(authorities: tuple[CertificateAuthority, CertificateAuthority]) -> Iterator[int]:
    yield from _tls_server(authorities[1], "127.0.0.1")


@pytest.fixture
def intercepting(authorities: tuple[CertificateAuthority, CertificateAuthority]) -> Iterator[InterceptingProxy]:
    proxy_ca, public_ca = authorities
    upstream_context = ssl.create_default_context(cafile=public_ca.ca_pem)
    proxy = InterceptingProxy(
        Address("127.0.0.1", 0), proxy_ca, passthrough=frozenset({"127.0.0.1"}), upstream_context=upstream_context
    )
    with proxy:
        yield proxy


def _tunnel(proxy: InterceptingProxy, host: str, port: int, ca: Path) -> http.client.HTTPSConnection:
    connection = http.client.HTTPSConnection(
        "127.0.0.1", proxy.port, timeout=30, context=ssl.create_default_context(cafile=ca)
    )
    connection.set_tunnel(host, port)
    return connection


def _ask(connection: http.client.HTTPSConnection, method: str, target: str, **kwargs: Any) -> tuple[int, bytes]:
    connection.request(method, target, **kwargs)
    answer = connection.getresponse()
    return answer.status, answer.read()


def test_intercepting_proxy_records_get_and_post_inside_one_tunnel(
    intercepting: InterceptingProxy, authorities: tuple[CertificateAuthority, CertificateAuthority], api_port: int
) -> None:
    connection = _tunnel(intercepting, "localhost", api_port, authorities[0].ca_pem)
    try:
        status, body = _ask(connection, "GET", "/drive/v3/files?corpora=user", headers={"Authorization": "Bearer t"})
        assert status == 200
        assert body == f"GET /drive/v3/files?corpora=user  host=localhost:{api_port} auth=Bearer t".encode()
        assert _ask(connection, "POST", "/drive/v3/files", body=b'{"a": 1}')[0] == 201
    finally:
        connection.close()
    exchanges, errors = intercepting.log.take()
    assert errors == []
    assert [(e.request.method, e.request.target, e.response.status) for e in exchanges] == [
        ("GET", "/drive/v3/files?corpora=user", 200),
        ("POST", "/drive/v3/files", 201),
    ]
    assert exchanges[1].request.body.data == b'{"a": 1}'


def test_intercepting_proxy_hides_secret_headers_in_the_log_but_not_on_the_wire(
    intercepting: InterceptingProxy, authorities: tuple[CertificateAuthority, CertificateAuthority], api_port: int
) -> None:
    connection = _tunnel(intercepting, "localhost", api_port, authorities[0].ca_pem)
    try:
        connection.request("GET", "/about", headers={"Authorization": "Bearer secret"})
        answer = connection.getresponse()
        body = answer.read()
        cookie = answer.getheader("Set-Cookie")
    finally:
        connection.close()
    assert b"auth=Bearer secret" in body
    assert cookie == "session=abc"
    exchange = intercepting.log.take()[0][0]
    assert exchange.request.headers.get("Authorization") == "<redacted>"
    assert exchange.response.headers.get("Set-Cookie") == "<redacted>"
    assert exchange.response.headers.get("Content-Type") == "text/plain"


def test_intercepting_proxy_reads_chunked_bodies(
    intercepting: InterceptingProxy, authorities: tuple[CertificateAuthority, CertificateAuthority], api_port: int
) -> None:
    connection = _tunnel(intercepting, "localhost", api_port, authorities[0].ca_pem)
    try:
        status, body = _ask(connection, "POST", "/upload", body=iter([b"abc", b"def"]), encode_chunked=True)
    finally:
        connection.close()
    assert (status, body.split(b" host=")[0]) == (201, b"POST /upload abcdef")
    assert intercepting.log.take()[0][0].request.body.data == b"abcdef"


def test_passthrough_hosts_are_forwarded_but_never_logged(
    intercepting: InterceptingProxy, authorities: tuple[CertificateAuthority, CertificateAuthority], token_port: int
) -> None:
    connection = _tunnel(intercepting, "127.0.0.1", token_port, authorities[0].ca_pem)
    try:
        status, body = _ask(connection, "POST", "/token", body=b"refresh_token=secret")
    finally:
        connection.close()
    assert status == 201
    assert body.startswith(b"POST /token refresh_token=secret")
    assert intercepting.log.take() == ([], [])


def test_a_plan_skips_the_requests_of_a_passthrough_host(
    intercepting: InterceptingProxy,
    authorities: tuple[CertificateAuthority, CertificateAuthority],
    api_port: int,
    token_port: int,
) -> None:
    api = ApiDescription([Operation("GET", "/files/{fileId}", frozenset())], [])
    session = WireSession(WirePlan((Edit(0, "GET /files/{fileId}", Change(Place("path", ("fileId",)), 0)),)), api)
    intercepting.wire(session)
    answers = []
    for host, port in (("127.0.0.1", token_port), ("localhost", api_port)):
        connection = _tunnel(intercepting, host, port, authorities[0].ca_pem)
        try:
            answers.append(_ask(connection, "GET", "/files/5")[1].split(b" ")[1])
        finally:
            connection.close()

    # The recording never holds the first request, so the place 0 of the plan is the second one.
    assert answers == [b"/files/5", b"/files/0"]
    log = session.log()
    assert log["requests"] == 1 and log["missed"] == []
    assert [changed["position"] for changed in log["changed"]] == [0]
    assert [exchange.request.target for exchange in intercepting.log.take()[0]] == ["/files/0"]


def test_a_request_without_host_gets_the_tunnel_host_in_the_log(
    intercepting: InterceptingProxy, authorities: tuple[CertificateAuthority, CertificateAuthority], api_port: int
) -> None:
    with socket.create_connection(("127.0.0.1", intercepting.port), timeout=30) as raw:
        raw.sendall(f"CONNECT localhost:{api_port} HTTP/1.1\r\nHost: localhost:{api_port}\r\n\r\n".encode())
        assert raw.recv(4096).startswith(b"HTTP/1.1 200")
        context = ssl.create_default_context(cafile=authorities[0].ca_pem)
        with context.wrap_socket(raw, server_hostname="localhost") as tls:
            tls.sendall(b"GET /about HTTP/1.1\r\nConnection: close\r\n\r\n")
            answer = b""
            while chunk := tls.recv(4096):
                answer += chunk
    assert answer.startswith(b"HTTP/1.1 200")
    exchange = intercepting.log.take()[0][0]
    assert exchange.request.headers.get("Host") == f"localhost:{api_port}"
    assert exchange.request.target == "/about"


def test_a_client_that_does_not_trust_the_proxy_ca_leaves_an_error(
    intercepting: InterceptingProxy, api_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = threading.Event()
    fail = intercepting.log.fail

    def record(message: str) -> None:
        fail(message)
        recorded.set()

    monkeypatch.setattr(intercepting.log, "fail", record)
    connection = http.client.HTTPSConnection(
        "127.0.0.1", intercepting.port, timeout=30, context=ssl.create_default_context()
    )
    connection.set_tunnel("localhost", api_port)
    with pytest.raises(ssl.SSLError):
        connection.request("GET", "/about")
    connection.close()
    assert recorded.wait(30)
    errors = intercepting.log.take()[1]
    assert len(errors) == 1
    assert "TLS handshake failed" in errors[0]


def test_plain_requests_to_the_forward_proxy_get_501(intercepting: InterceptingProxy) -> None:
    assert _call(intercepting.port, "GET", "http://example.com/a")[0] == 501


def test_absolute_targets_turn_into_origin_form() -> None:
    assert _TunnelHandler._origin_form("https://www.googleapis.com/drive/v3/files?q=1") == "/drive/v3/files?q=1"
    assert _TunnelHandler._origin_form("https://www.googleapis.com") == "/"
    assert _TunnelHandler._origin_form("/files") == "/files"
    assert _TunnelHandler._origin_form("http://localhost:8081?next=/a") == "/?next=/a"
    assert _TunnelHandler._origin_form("HTTP://localhost:8081/a") == "/a"
    assert _TunnelHandler._origin_form("/a?u=http://x/y") == "/a?u=http://x/y"


def test_jvm_settings_point_the_listener_at_the_running_proxy(intercepting: InterceptingProxy) -> None:
    settings = intercepting.jvm_settings(Path("/x/trust.p12"), "pw")
    assert settings.properties == {
        "lesstests.proxy.host": "127.0.0.1",
        "lesstests.proxy.port": str(intercepting.port),
        "lesstests.truststore": "/x/trust.p12",
        "lesstests.truststore.password": "pw",
    }
    assert settings.listeners == ("lesstests.LesstestsProxyListener",)


def test_a_client_that_drops_its_tunnel_leaves_no_traceback(
    intercepting: InterceptingProxy,
    authorities: tuple[CertificateAuthority, CertificateAuthority],
    api_port: int,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = intercepting._server
    assert server is not None
    finished = threading.Event()
    handle = server.process_request_thread

    def serve(request: socket.socket, address: tuple[str, int]) -> None:
        handle(request, address)
        finished.set()

    monkeypatch.setattr(server, "process_request_thread", serve)
    raw = socket.create_connection(("127.0.0.1", intercepting.port), timeout=30)
    raw.sendall(f"CONNECT localhost:{api_port} HTTP/1.1\r\n\r\n".encode())
    assert raw.recv(4096).startswith(b"HTTP/1.1 200")
    tls = ssl.create_default_context(cafile=authorities[0].ca_pem).wrap_socket(raw, server_hostname="localhost")

    # A zero linger close sends a reset, the way an exiting JVM drops its connections.
    tls.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    tls.close()
    assert finished.wait(30)
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("target", "expected_target"),
    [
        ("http://localhost:8081/pets/find?q=1", "/pets/find?q=1"),
        ("/pets/find?q=1", "/pets/find?q=1"),
        ("/pets/find?next=http://x/y", "/pets/find?next=http://x/y"),
        ("http://localhost:8081?next=/a", "/?next=/a"),
    ],
)
def test_default_proxy_forwards_fixed_port_targets_to_its_own_backend(
    upstream: Address, target: str, expected_target: str
) -> None:
    with RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy:
        status, body = _call(proxy.port, "GET", target)
        exchanges, errors = proxy.log.take()
    assert status == 200
    assert body == f"GET {expected_target} ".encode()
    assert exchanges[0].request.target == expected_target
    assert not errors


def test_a_tunnel_outlives_a_service_that_closes_after_its_answer(
    intercepting: InterceptingProxy, authorities: tuple[CertificateAuthority, CertificateAuthority], api_port: int
) -> None:
    connection = _tunnel(intercepting, "localhost", api_port, authorities[0].ca_pem)
    try:
        assert _ask(connection, "GET", "/last")[0] == 200
        assert _ask(connection, "POST", "/next", body=b"one")[0] == 201
    finally:
        connection.close()
    exchanges, errors = intercepting.log.take()
    assert [exchange.request.target for exchange in exchanges] == ["/last", "/next"] and not errors


def test_tunnel_does_not_repeat_a_post_after_the_service_accepts_it(
    intercepting: InterceptingProxy,
    authorities: tuple[CertificateAuthority, CertificateAuthority],
    api_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[bytes] = []

    def accept_then_close(handler: TlsEchoHandler) -> None:
        writes.append(handler.rfile.read(int(handler.headers["Content-Length"])))
        handler.close_connection = True

    monkeypatch.setattr(TlsEchoHandler, "do_POST", accept_then_close)
    connection = _tunnel(intercepting, "localhost", api_port, authorities[0].ca_pem)
    try:
        assert _ask(connection, "GET", "/")[0] == 200
        assert _ask(connection, "POST", "/increment", body=b"one")[0] == 502
    finally:
        connection.close()
    assert writes == [b"one"]


@pytest.mark.parametrize(
    "upload",
    [
        b"Content-Length: 6\r\n\r\nabc",
        b"Transfer-Encoding: Chunked \t\r\n\r\n3\r\nab",
        b"Transfer-Encoding: gzip, chunked\r\n\r\n3\r\nab",
        b"Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n",
        b"Transfer-Encoding: chunked\r\n\r\n2\r\nabc\r\n0\r\n\r\n",
    ],
)
def test_incomplete_upload_is_never_sent_as_a_complete_write(upstream: Address, upload: bytes) -> None:
    with (
        RecordingProxy(Address("127.0.0.1", 0), upstream) as proxy,
        socket.create_connection(("127.0.0.1", proxy.port), timeout=30) as client,
    ):
        client.sendall(b"POST /save HTTP/1.1\r\nHost: x\r\nConnection: close\r\n" + upload)
        client.shutdown(socket.SHUT_WR)
        assert client.recv(4096).startswith(b"HTTP/1.1 400")
        exchanges, errors = proxy.log.take()
    assert not exchanges
    assert len(errors) == 1


def test_tunnel_replaces_a_closed_idle_connection_before_a_post(
    intercepting: InterceptingProxy,
    authorities: tuple[CertificateAuthority, CertificateAuthority],
    api_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[bytes] = []
    closed = threading.Event()

    def close_after_reply(handler: TlsEchoHandler) -> None:
        handler._echo()
        handler.close_connection = True
        handler.connection.shutdown(socket.SHUT_WR)
        closed.set()

    def write(handler: TlsEchoHandler) -> None:
        writes.append(handler.rfile.read(int(handler.headers["Content-Length"])))
        handler.send_response(201)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    monkeypatch.setattr(TlsEchoHandler, "do_GET", close_after_reply)
    monkeypatch.setattr(TlsEchoHandler, "do_POST", write)
    connection = _tunnel(intercepting, "localhost", api_port, authorities[0].ca_pem)
    try:
        assert _ask(connection, "GET", "/")[0] == 200
        assert closed.wait(30)
        assert _ask(connection, "POST", "/increment", body=b"one")[0] == 201
    finally:
        connection.close()
    assert writes == [b"one"]


def test_a_wire_plan_or_a_fault_needs_the_answer_buffered() -> None:
    from lesstests.record.proxy import _LoggingServer

    server = object.__new__(_LoggingServer)
    server.fault = server.wire = None
    assert not server.buffer_response
    server.wire = WireSession(WirePlan(), ApiDescription([], []))
    assert server.buffer_response
    server.wire = None
    server.fault = object.__new__(ProxyFault)
    assert server.buffer_response
