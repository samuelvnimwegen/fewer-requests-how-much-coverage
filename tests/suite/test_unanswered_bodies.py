import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.layout import Call, SuiteRecording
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
    const server = http.createServer((request, response) => {
      if (kind === "socket-early") response.writeHead(401).end();
      else response.destroy();
    });
    await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
    await new Promise(resolve => {
      const request = http.request("http://127.0.0.1:" + server.address().port + "/send", {method:"POST"});
      request.on("error", resolve);
      request.on("response", res => res.resume().on("end", () => { request.destroy(); resolve(); }));
      if (kind === "socket-ended") request.end("field=value");
      else request.write("field=");
    });
    server.close();
  } else {
    const body = kind === "flowing" ? new ReadableStream({pull(c) {c.enqueue(new Uint8Array([1]));}}) :
      kind === "endless" || kind === "exit" ? new ReadableStream({}) : "field=value";
    const request = new Request("http://example.test/send", {method:"POST", body, duplex:"half"});
    if (kind === "locked" || kind === "early") request.body.getReader();
    if (kind === "used") await request.text();
    if (kind === "early") {
      assert.equal(wrap(() => new Response(null, {status:401}))(request).status, 401);
    } else if (kind === "reject") {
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
        [node, "-e", script, plugin / "marks.cjs", plugin / "fetch-app.cjs", case], env=env, check=True, timeout=60
    )
    return SuiteJoin.read(folder / "marks.jsonl")


@pytest.mark.parametrize("case", ["throw", "reject", "lock-in-handler", "socket-ended"])
def test_failed_request_keeps_the_complete_upload(tmp_path: Path, case: str) -> None:
    join = _record(tmp_path, case)
    (call,) = join.run_folder(tmp_path).calls
    assert (call.status, call.target, call.request_body) == (None, "/send", b"field=value")
    assert join.unanswered == 1


@pytest.mark.parametrize(
    "case", ["endless", "flowing", "exit", "locked", "used", "early", "socket-early", "socket-partial"]
)
def test_join_keeps_incomplete_uploads_without_claiming_fields(tmp_path: Path, case: str) -> None:
    join = _record(tmp_path, case)
    (call,) = join.run_folder(tmp_path).calls
    assert call.status == (401 if case.endswith("early") else None)
    assert call.request_body == b""
    assert call.incomplete_upload
    assert join.unanswered == int(not case.endswith("early"))
    assert SuiteRecording.load(tmp_path / "suite.jsonl").calls == [call]


def test_incomplete_uploads_keep_the_passing_owners_for_every_budget(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tests = ["first", "second", "copy", "also", "bad"]
    calls = [
        Call.from_dict({"test": test, "method": "POST", "target": "/upload", "status": 401, "incomplete_upload": True})
        for test in ("first", "first", "second", "bad")
    ]
    calls += [Call(test, "POST", "/upload", 401) for test in ("copy", "also")]
    path = tmp_path / "suite.jsonl"
    SuiteRecording(tests, {**dict.fromkeys(tests, "passed"), "bad": "failed"}, calls).save(path)
    out = tmp_path / "pick"
    args = ["reduce", "--recording", str(path), "--out", str(out), "--report", "--budgets"]
    cli.main([*args, "cover", "50"])
    for name in ("cover", "50"):
        assert (out / f"{name}.txt").read_text().splitlines() == ["first", "second"]
    message = "3 calls have an incomplete upload"
    assert message in capsys.readouterr().out
    assert message in (out / "report.md").read_text()
    cli.main(["why", "first", "--recording", str(path), "--pick", str(out)])
    assert "incomplete upload" in capsys.readouterr().out
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["incomplete_uploads"] == 3 and "required_tests" not in summary
    with pytest.raises(SystemExit):
        cli.main([*args, "25"])
    assert "incomplete upload" in capsys.readouterr().err
    keep = tmp_path / "keep"
    keep.write_text("first\ncopy\n")
    cli.main([*args, "75", "--keep", str(keep)])
    assert (out / "75.txt").read_text().splitlines() == ["first", "second", "copy"]
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["required_tests"] == 2 and summary["picks"]["75%"]["only_keep"] == 1


def test_cache_preserves_incomplete_uploads_with_a_large_answer(tmp_path: Path) -> None:
    from lesstests.suite.layout import SuiteFile

    path = tmp_path / "suite.jsonl"
    call = Call("one", "POST", "/", 413, answer_body=b"x" * 8192, incomplete_upload=True)
    SuiteRecording(["one"], {"one": "passed"}, [call]).save(path)
    with path.open() as stream:
        source = SuiteFile(stream, remember=True)
        assert list(source) == list(source) == [call]
    with pytest.raises(ValueError, match="incomplete upload"):
        Call("one", "POST", "/", 413, request_body=b"partial", incomplete_upload=True)


def test_incomplete_upload_and_keep_reserve_seats_beside_a_form_field(tmp_path: Path) -> None:
    import gzip

    tests = ["form", "cut", "listed", "copy"]
    calls = [
        Call("form", "POST", "/", 401, gzip.compress(b"flavor=lime"), codings=("gzip", "")),
        Call("cut", "POST", "/", 401, incomplete_upload=True),
        Call("listed", "POST", "/", 401),
        Call("copy", "POST", "/", 401),
    ]
    path, keep, out = tmp_path / "suite.jsonl", tmp_path / "keep", tmp_path / "pick"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(path)
    keep.write_text("listed\n")
    cli.main(["reduce", "--recording", str(path), "--keep", str(keep), "--out", str(out), "--budgets", "cover", "75"])
    for label in ("cover", "75"):
        assert (out / f"{label}.txt").read_text().splitlines() == ["form", "cut", "listed"]
    summary = json.loads((out / "reduction.json").read_text())
    assert summary["items"]["fields"] == summary["incomplete_uploads"] == summary["required_tests"] == 1


def test_combine_keeps_the_only_incomplete_upload_across_parts(tmp_path: Path) -> None:
    first, second, out = tmp_path / "first", tmp_path / "second", tmp_path / "pick"
    SuiteRecording(["copy"], {"copy": "passed"}, [Call("copy", "POST", "/", 401)]).save(first)
    call = Call("cut", "POST", "/", 401, incomplete_upload=True)
    SuiteRecording(["cut"], {"cut": "passed"}, [call]).save(second)
    cli.main(["reduce", "--recording", str(first), "--recording", str(second), "--same-api", "--out", str(out)])
    assert (out / "part-1/cover.txt").read_bytes() == b""
    assert (out / "part-2/cover.txt").read_text() == "cut\n"
    assert json.loads((out / "reduction.json").read_text())["incomplete_uploads"] == 1
