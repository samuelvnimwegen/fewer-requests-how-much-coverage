import json
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.items import TrafficItems
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.watch import Mark, SuiteJoin


def test_single_service_bytes_and_items_are_unchanged(tmp_path: Path) -> None:
    exchange = '{"ns": 5, "method": "GET", "target": "/shop:/items", "status": 200}'
    (tmp_path / "exchanges.jsonl").write_text(exchange + "\n")
    SuiteJoin([Mark("a", 0, 10, "passed")]).write(tmp_path)
    path = tmp_path / "suite.jsonl"
    assert path.read_text().splitlines()[1] == (
        '{"test": "a", "method": "GET", "target": "/shop:/items", "status": 200, "request_body": "", "answer_body": ""}'
    )
    assert TrafficItems(SuiteRecording.load(path)).of(["a"]).items == {
        ("operation", "GET /shop:/items"),
        ("status", "GET /shop:/items", "200"),
    }


def test_services_keep_distinct_routes_and_readbacks(tmp_path: Path) -> None:
    calls = [
        Call("a", "POST", "/items", 201, b'{"a":"value"}', b'{"resourceId":1}', "login"),
        Call("a", "GET", "/items/1", 200, answer_body=b'{"a":"value"}', service="shop"),
        Call("b", "GET", "/books", 200, service="shop"),
        Call("b", "GET", "/books?q=books", 200, service="login"),
    ]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(["a", "b"], {"a": "passed", "b": "passed"}, calls).save(path)
    rec = SuiteRecording.load(path)
    assert rec.calls == calls
    assert {row["target"] for row in map(json.loads, path.read_text().splitlines()[1:])} == {
        "/items",
        "/items/1",
        "/books",
        "/books?q=books",
    }
    items = TrafficItems(rec)
    assert not any(item[0] == "readbacks" for item in items.of(["a"]).items)
    assert ("operation", "GET shop:/books") in items.of(["b"]).items
    assert ("operation", "GET login:/{name}") in items.of(["b"]).items


@pytest.mark.parametrize(
    "extra",
    [
        ["--listen", "0"],
        ["--upstream", "1"],
        ["--service", "a", "0", "1"],
        ["--service", "x:y", "0", "1"],
        ["--service", "a/b", "0", "1"],
        ["--service", "b", "1", "2"],
    ],
)
def test_bad_service_mapping_fails_before_opening_a_log(tmp_path: Path, extra: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["watch", "--out", str(tmp_path), "--service", "a", "0", "1", *extra])
    assert not (tmp_path / "exchanges.jsonl").exists()


def test_control_marks_span_services_and_both_commands_warn_for_an_empty_service(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.request import urlopen

    from lesstests.suite.watch import Watch

    class Api(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.end_headers()
            assert isinstance(self.server, ThreadingHTTPServer)
            self.wfile.write(str(self.server.server_port).encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    def serve(watch: Watch, ready: object) -> None:
        with watch:
            assert callable(ready)
            ready()
            control = f"http://127.0.0.1:{watch.control_port}"
            with urlopen(control + "/start", data=b"test") as result:
                assert result.status == 204
            for name, api in zip(["shop_1", "shop-2"], servers, strict=True):
                with urlopen(watch.service_urls[name] + "/items") as response:
                    assert int(response.read()) == api.server_port
            with urlopen(control + "/passed", data=b"test") as result:
                assert result.status == 204

    monkeypatch.setattr(Watch, "serve", serve)
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), Api) for _ in range(2)]
    args = ["watch", "--out", str(tmp_path), "--control", "0", "--service", "unused", "0", str(servers[0].server_port)]
    for name, server in zip(["shop_1", "shop-2"], servers, strict=True):
        args.extend(["--service", name, "0", str(server.server_port)])
        Thread(target=server.serve_forever, daemon=True).start()
    try:
        cli.main(args)
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()
    output = capsys.readouterr()
    assert "shop_1: http://" in output.out and "shop-2: http://" in output.out
    assert "No requests recorded for service unused" in output.err
    cli.main(["join", "--run", str(tmp_path)])
    assert "No requests recorded for service unused" in capsys.readouterr().err
    recording = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert recording.tests == ["test"]
    assert recording.unowned == 0
    assert [call.service for call in recording.calls] == ["shop_1", "shop-2"]
    assert {item[1] for item in TrafficItems(recording).of(["test"]).items} == {
        "GET shop_1:/items",
        "GET shop-2:/items",
    }


def test_successful_readbacks_are_distinct_per_service() -> None:
    calls = [
        call
        for service in ("1", "2")
        for call in [
            Call("a", "POST", "/items", 201, b'{"a":"value"}', b'{"resourceId":1}', service),
            Call("a", "GET", "/items/1", 200, answer_body=b'{"a":"value"}', service=service),
        ]
    ]
    items = TrafficItems(SuiteRecording(["a"], {"a": "passed"}, calls)).of(["a"]).items
    assert {item for item in items if item[0] == "readbacks"} == {
        ("readbacks", "1:/items", "a"),
        ("readbacks", "2:/items", "a"),
    }
