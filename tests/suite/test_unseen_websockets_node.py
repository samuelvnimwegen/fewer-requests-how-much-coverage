"""A WebSocket that a Node test opens around the proxy must keep its test."""

import json
import os
import shutil
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.record.proxy import Address
from lesstests.suite.layout import SuiteRecording
from lesstests.suite.watch import Watch


@pytest.fixture
def node() -> str:
    executable = shutil.which("node")
    if executable is None:
        pytest.skip("Node is not installed")
    return executable


def _hash(target: str) -> str:
    return sha256(target.encode()).hexdigest()


WINDOWS = r"""
const http = require("node:http");
const Marks = require(process.argv[1]);
const open = (path, Upgrade = "websocket") => new Promise(done => {
  const headers = Upgrade ? { Connection: "Upgrade", Upgrade } : {};
  http.get({ host: "127.0.0.1", port: 1, path, headers }).on("error", () => setTimeout(done, 2));
});
(async () => {
  const marks = new Marks();
  for (const name of ["rest", "one", "left", "right"]) marks.select(name, "api.js", [name]);
  await open("/setup");
  marks.start("rest");
  await open("/chat", "");
  await open("/chat", "h2c");
  marks.end("rest", "passed");
  await new Promise(done => setTimeout(done, 2));
  await open("/between");
  marks.start("one");
  await open("/chat?token=secret");
  await open("http://127.0.0.1:7/chat?a=1", "WebSocket");
  await open("http://127.0.0.1:7?a=1");
  marks.end("one", "passed");
  marks.start("left");
  marks.start("right");
  await open("/shared");
  marks.end("left", "passed");
  marks.end("right", "passed");
  await new Promise(done => setTimeout(done, 2));
  await open("/late");
  marks.write();
  await open("/after");
})();
"""


def _rows(node: str, folder: Path, before: str = "", **more: str) -> list[dict[str, object]]:
    env = {**os.environ, "LESSTESTS_RUNNER": "jest", "LESSTESTS_MARKS": str(folder / "marks.jsonl"), **more}
    script = [node, "-e", before + WINDOWS, str(Watch.plugin_folder() / "marks.cjs")]
    subprocess.run(script, cwd=folder, env=env, check=True, timeout=60)
    return [json.loads(line) for line in (folder / "marks.jsonl").read_text().splitlines()]


def test_a_websocket_counts_for_the_tests_that_run_and_for_no_neighbour(node: str, tmp_path: Path) -> None:
    rows = _rows(node, tmp_path)
    assert [row.get("websockets") for row in rows] == [
        None,
        [_hash("/chat?token=secret"), _hash("/chat?a=1"), _hash("/?a=1")],
        [_hash("/shared")],
        [_hash("/shared")],
    ]
    assert [row.get("websockets_before") for row in rows] == [
        [_hash("/setup"), _hash("/between"), _hash("/late")],
        None,
        None,
        None,
    ]
    assert "secret" not in (tmp_path / "marks.jsonl").read_text()


def test_the_in_process_recorder_needs_no_note(node: str, tmp_path: Path) -> None:
    rows = _rows(node, tmp_path, LESSTESTS_EXCHANGES=str(tmp_path / "exchanges.jsonl"))
    assert not any("websockets" in row or "websockets_before" in row for row in rows)


def test_an_old_node_version_without_the_channel_runs_as_before(node: str, tmp_path: Path) -> None:
    rows = _rows(node, tmp_path, "require('node:diagnostics_channel').subscribe = undefined;")
    assert [row["outcome"] for row in rows] == ["passed"] * 4
    assert not any("websockets" in row or "websockets_before" in row for row in rows)


SUITE = r"""
const { test, before, after } = require("node:test");
const http = require("node:http");
const { createHash } = require("node:crypto");
const proxy = Number(process.env.PROXY);
let server, port;
const get = (path, more = {}, direct = false) => new Promise((done, fail) => {
  const headers = { Host: `127.0.0.1:${port}`, ...more };
  const target = direct ? { port, path } : { port: proxy, path: `http://127.0.0.1:${port}${path}` };
  const request = http.get({ host: "127.0.0.1", ...target, headers, agent: false });
  request.on("response", answer => answer.resume().on("end", done));
  request.on("upgrade", (_, socket) => socket.on("close", done).end()).on("error", fail);
});
const chat = direct => get("/chat?room=1", { Connection: "Upgrade", Upgrade: "websocket" }, direct);
before(async () => {
  server = http.createServer((_, answer) => answer.end("ok")).on("upgrade", (_, socket) => {
    socket.on("error", () => {});
    socket.end("HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\n");
  });
  await new Promise(done => server.listen(0, "127.0.0.1", done));
  port = server.address().port;
});
after(() => server.close());
test("rest", () => get("/items"));
test("around", async () => { await get("/items"); await chat(true); });
test("through", async () => { await get("/items"); await chat(false); });
test("both", async () => { await get("/items"); await chat(false); await chat(true); });
test("own client", async () => {
  await get("/items");
  await new Promise(done => { new WebSocket(`ws://127.0.0.1:${port}/chat`).onerror = done; });
});
"""


def test_only_a_websocket_around_the_proxy_is_reported(
    node: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "api.test.js").write_text(SUITE)
    run = tmp_path / "run"
    with Watch(Address("127.0.0.1", 0), None, run) as watch:
        command = [node, str(watch.plugin_folder() / "run.cjs"), "node", "--marks", str(run / "marks.jsonl")]
        env = {**os.environ, "PROXY": str(watch.port)}
        result = subprocess.run(
            [*command, "--", "api.test.js"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60
        )
    assert result.returncode == 0, result.stdout + result.stderr
    cli.main(["join", "--run", str(run)])
    assert "3 passing tests opened a WebSocket that went around the proxy, such as " in capsys.readouterr().out
    unseen = SuiteRecording.load(run / "suite.jsonl").unseen_websockets
    names = {test.rpartition("/")[2]: count for test, count in unseen.items()}
    assert names == {"around@1": 1, "both@1": 1, "own%20client@1": 1}
    cli.main(["reduce", "--recording", str(run / "suite.jsonl"), "--out", str(tmp_path / "pick")])
    kept = (tmp_path / "pick/cover.txt").read_text().splitlines()
    assert unseen.keys() <= set(kept)
