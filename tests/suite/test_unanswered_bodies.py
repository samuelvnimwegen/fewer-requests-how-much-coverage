import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.watch import SuiteJoin, Watch


def _record(folder: Path, case: str) -> SuiteJoin:
    node = shutil.which("node")
    if not node:
        pytest.skip("Needs Node")
    if case.startswith("socket") and tuple(
        map(int, subprocess.check_output([node, "-p", "process.versions.node"], text=True).split(".")[:2])
    ) < (22, 23):
        pytest.skip("Needs Node with HTTP creation events")
    script = r"""
const assert = require("node:assert/strict");
const http = require("node:http");
const Marks = require(process.argv[1]);
const wrap = require(process.argv[2]);
const kind = process.argv[3];
const failure = Error("expected");
const marks = new Marks();
marks.select(1, "api.js", [kind]);
marks.start(1);
(async () => {
  if (kind.startsWith("socket")) {
    const server = http.createServer((request, response) => response.destroy());
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    await new Promise(resolve => {
      const request = http.request("http://127.0.0.1:" + server.address().port + "/send", {method:"POST"});
      request.on("error", resolve);
      if (kind === "socket-ended") request.end("field=value");
      else request.write("field=");
    });
    server.close();
  } else {
    const body = kind === "flowing" ? new ReadableStream({pull(c) {c.enqueue(new Uint8Array([1]));}}) :
      kind === "endless" || kind === "exit" ? new ReadableStream({}) : "field=value";
    const request = new Request("http://example.test/send", {method:"POST", body, duplex:"half"});
    if (kind === "locked") request.body.getReader();
    if (kind === "used") await request.text();
    if (kind === "reject") {
      await assert.rejects(wrap(async () => { throw failure; })(request), e => e === failure);
    } else {
      assert.throws(() => wrap(req => {
        if (kind === "lock-in-handler") req.body.getReader();
        throw failure;
      })(request), e => e === failure);
    }
  }
  marks.end(1, "passed");
  marks.write();
  if (kind === "exit") process.exit(0);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    plugin = Watch.plugin_folder()
    env = dict(
        os.environ,
        LESSTESTS_MARKS=str(folder / "marks.jsonl"),
        LESSTESTS_EXCHANGES=str(folder / "exchanges.jsonl"),
        LESSTESTS_FILE="",
        LESSTESTS_RUNNER="mocha",
    )
    subprocess.run(
        [node, "-e", script, plugin / "marks.cjs", plugin / "fetch-app.cjs", case], env=env, check=True, timeout=5
    )
    return SuiteJoin.read(folder / "marks.jsonl")


@pytest.mark.parametrize("case", ["throw", "reject", "lock-in-handler", "socket-ended"])
def test_failed_request_keeps_the_complete_upload(tmp_path: Path, case: str) -> None:
    join = _record(tmp_path, case)
    (call,) = join.run_folder(tmp_path).calls
    assert (call.status, call.target, call.request_body) == (None, "/send", b"field=value")
    assert join.unanswered == 1


@pytest.mark.parametrize("case", ["endless", "flowing", "exit", "locked", "used", "socket-partial"])
def test_join_refuses_an_unknown_or_partial_upload(tmp_path: Path, case: str) -> None:
    join = _record(tmp_path, case)
    with pytest.raises(ValueError, match="Incomplete upload"):
        join.run_folder(tmp_path)
    assert not (tmp_path / "suite.jsonl").exists()
