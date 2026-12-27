import gzip
import json
import sys
import types
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.answers import Answer, ValueFilter
from lesstests.api_traffic.request_response import Body, Headers, HttpResponse
from lesstests.suite.layout import Call, SuiteRecording


def _reduce(tmp_path: Path, calls: list[Call]) -> dict:
    tests = [c.test for c in calls]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(path)
    assert SuiteRecording.load(path).calls == calls
    cli.main(["reduce", "--recording", str(path), "--out", str(tmp_path / "out")])
    return json.loads((tmp_path / "out/reduction.json").read_text())


def test_reduce_counts_each_unreadable_body_once_even_for_repeated_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "brotli", None)
    stats = _reduce(
        tmp_path,
        [
            Call("a", "POST", "/a", 200, b"\xffraw", b"\xffdata", codings=("deflate", "br")),
            Call("b", "POST", "/a", 200, b"\xffraw", b"\xffdata", codings=("deflate", "br")),
            Call("c", "POST", "/a", 200, b"\xffdata", b"\xffdata", codings=("zstd", "stacked")),
            Call("d", "POST", "/a", 200, b"", b"\xffbad", codings=("br", "gzip")),
        ],
    )
    assert stats["unreadable"] == {"br": 2, "deflate": 2, "zstd": 1, "stacked": 1, "gzip": 1}
    output = capsys.readouterr().out
    assert "7" in output and "Brotli" in output and "deflate" in output and "zstd" in output


def test_explicit_brotli_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Decoder:
        def process(self, data: bytes, output_buffer_limit: int) -> bytes:
            assert 0 < output_buffer_limit <= 16 * 1024 * 1024 + 1
            return b'{"a":1,"extra":2}' if data == b"wide" else b'{"a":1}'

        def is_finished(self) -> bool:
            return True

    monkeypatch.setitem(sys.modules, "brotli", types.SimpleNamespace(Decompressor=Decoder, error=ValueError))
    calls = [
        Call("a", "POST", "/a", 200, b"small", b"small", codings=("br", "br")),
        Call("b", "POST", "/a", 200, b"wide", b"wide", codings=("br", "br")),
        Call("c", "POST", "/a", 200, b"wide", b"wide"),
    ]
    stats = _reduce(tmp_path, calls)
    assert stats["items"] == {"fields": 2, "answer": 2, "status": 1, "operation": 1}
    assert (tmp_path / "out/cover.txt").read_text() == "b\n"
    assert "unreadable" not in stats
    assert calls[2].answer_json is None
    response = HttpResponse(200, "", Headers((("Content-Encoding", "BR"),)), Body(b"wide"))
    assert Answer.read(response, 1, ValueFilter(set(), ())).body == {"a": 1, "extra": 2}


def test_incomplete_stream_is_not_a_valid_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Decoder:
        def process(self, data: bytes, output_buffer_limit: int) -> bytes:
            return b'{"incomplete":true}'

        def is_finished(self) -> bool:
            return False

    monkeypatch.setitem(sys.modules, "brotli", types.SimpleNamespace(Decompressor=Decoder, error=ValueError))
    stats = _reduce(tmp_path, [Call("a", "POST", "/a", 200, b"", b"\xffdata", codings=("", "br"))])
    assert stats["unreadable"] == {"br": 1}
    assert "answer" not in stats["items"]


def test_known_stacks_never_infer_a_second_decoding(tmp_path: Path) -> None:
    stats = _reduce(tmp_path, [Call("a", "POST", "/a", 200, b"", gzip.compress(b'{"a":1}'), codings=("", "stacked"))])
    assert "answer" not in stats["items"]
    assert stats["unreadable"] == {"stacked": 1}


def test_big_coded_calls_survive_cached_passes(tmp_path: Path) -> None:
    from lesstests.suite.layout import SuiteFile

    call = Call("a", "POST", "/a", 200, b"data" * 2000, b"body", codings=("deflate", "br"))
    path = tmp_path / "suite"
    SuiteRecording(["a"], {"a": "passed"}, [call]).save(path)
    with path.open() as f:
        source = SuiteFile(f, remember=True)
        assert list(source) == list(source) == [call]


def test_watch_keeps_only_coding_labels(tmp_path: Path) -> None:
    import time
    from http.client import HTTPConnection
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    from lesstests.record.proxy import Address
    from lesstests.suite.watch import Mark, SuiteJoin, Watch

    class Api(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["content-length"]))
            self.send_response(200)
            self.send_header("Content-Encoding", "GZIP")
            self.send_header("Content-Encoding", "br")
            self.end_headers()
            self.wfile.write(b"data")

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Api) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            start = time.time_ns()
            with Watch(Address("127.0.0.1", 0), Address("127.0.0.1", server.server_port), tmp_path) as watch:
                client = HTTPConnection("127.0.0.1", watch.port, timeout=5)
                client.request("POST", "/a", body=b"request", headers={"Content-Encoding": "unknown-private-marker"})
                assert client.getresponse().read() == b"data"
                client.close()
            SuiteJoin([Mark("a", start, time.time_ns(), "passed")]).write(tmp_path)
            assert SuiteRecording.load(tmp_path / "suite.jsonl").calls[0].codings == ("other", "stacked")
            for name in ("exchanges.jsonl", "suite.jsonl"):
                assert "unknown-private-marker" not in (tmp_path / name).read_text()
        finally:
            server.shutdown()
            thread.join()


def test_brotli_limit_and_wrong_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.api_traffic.request_body_decompression import Brotli

    class Decoder:
        def process(self, data: bytes, output_buffer_limit: int) -> bytes:
            if data == b"fail":
                raise ValueError()
            return b"x" * output_buffer_limit

        def is_finished(self) -> bool:
            return True

    monkeypatch.setattr(Brotli, "LIMIT", 10)
    monkeypatch.setitem(sys.modules, "brotli", types.SimpleNamespace(Decompressor=Decoder, error=ValueError))
    assert Brotli.read(b"wide") is None
    assert Brotli.read(b"fail") is None


def test_missing_package_warns_and_compares_one_opaque_leaf(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "brotli", None)
    response = HttpResponse(200, "", Headers((("Content-Encoding", "br"),)), Body(b"\xff"))
    with pytest.warns(UserWarning, match="Brotli"):
        answer = Answer.read(response, 1, ValueFilter(set(), ()))
    assert answer.root == "base64" and answer.body == "/w=="


def test_invalid_coding_cannot_be_used_as_a_report_label() -> None:
    with pytest.raises(ValueError, match="coding"):
        Call.from_dict({"test": "a", "method": "GET", "target": "/", "status": 200, "codings": ["br", "untrusted"]})


@pytest.mark.parametrize("label", ["utf-8", "aws-chunked", "gzip", "br", "zstd", "deflate", "gzip, br"])
def test_plain_utf8_keeps_its_fields_despite_a_bad_label(
    tmp_path: Path, label: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import warnings

    from lesstests.suite.plugin.lesstests_marks import coding

    monkeypatch.setitem(sys.modules, "brotli", None)
    data = '{"name":"café"}'.encode()
    calls = [Call("a", "POST", "/a", 200, data, data, codings=(coding(label), coding(label)))]
    stats = _reduce(tmp_path, calls)
    assert "unreadable" not in stats
    assert stats["items"] == {"fields": 1, "answer": 1, "status": 1, "operation": 1}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        response = HttpResponse(200, "", Headers((("Content-Encoding", label),)), Body(data))
        answer = Answer.read(response, 1, ValueFilter(set(), ()))
    assert answer.root == "$" and answer.body == {"name": "café"}
    assert Call.plain(b"plain text", coding(label)) == b"plain text"
