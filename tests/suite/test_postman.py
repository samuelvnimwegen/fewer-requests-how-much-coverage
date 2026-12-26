import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.layout import Call, SuiteRecording
from lesstests.suite.postman import PostmanCollection, PostmanRun


@pytest.fixture
def original(tmp_path: Path) -> Path:
    item = {"name": "same #/\n", "request": {"method": "GET", "url": "{{base}}/pets"}}
    event = [{"listen": "test", "script": {"exec": ["pm.test('ok', () => {})"]}}]
    folder = {"name": "pets", "auth": {"type": "basic"}, "event": event, "item": [item, dict(item, event=event)]}
    collection = {
        "info": {"name": "example"},
        "variable": [{"key": "base", "value": "http://localhost"}],
        "auth": {"type": "noauth"},
        "event": event,
        "item": [
            dict(folder, disabled=True),
            folder,
            folder,
            dict(item, disabled=True),
            dict(item, request={"disabled": True}),
        ],
    }
    path = tmp_path / "source.json"
    path.write_text(json.dumps(collection))
    return path


def test_export_preserves_original_item_and_ancestors(original: Path, tmp_path: Path) -> None:
    collection = PostmanCollection(original, None)
    assert collection.tests == [
        f"postman#/{folder}:pets/{number}:same%20%23%2F%0A" for folder in (2, 3) for number in (1, 2)
    ]
    kept, out = tmp_path / "kept", tmp_path / "picked.json"
    kept.write_text(collection.tests[3] + "\n")
    before = json.loads(original.read_text())
    cli.main(["postman", "--collection", str(original), "--kept", str(kept), "--export", str(out)])
    folder = before["item"][2]
    assert json.loads(out.read_text()) == dict(before, item=[dict(folder, item=[folder["item"][1]])])
    assert json.loads(original.read_text()) == before
    with pytest.raises(FileExistsError):
        collection.export(original)


@pytest.mark.parametrize("selection", ["", "postman#/1:pets/1:same", "unknown"])
def test_empty_and_unknown_picks_never_run_the_suite(original: Path, tmp_path: Path, selection: str) -> None:
    kept = tmp_path / "kept"
    kept.write_text(selection)
    with pytest.raises(ValueError, match="No enabled|Unknown"):
        PostmanCollection(original, kept)


def _visit(position: int, *targets: str, **fields: Any) -> dict[str, Any]:
    calls = [Call("", "GET", target, 200, b"", b'{"ok":true}').to_dict() for target in targets]
    return dict({"position": position, "iteration": 0, "assertions": 1, "sent": True, "calls": calls}, **fields)


def test_run_order_and_worst_result_across_iterations_and_loops(tmp_path: Path) -> None:
    run = PostmanRun(
        ["a", "b", "c", "skipped", "jumped"],
        [
            _visit(2, "/pre", "/main", "/extra"),
            _visit(0, "/bad", failed=True),
            _visit(0, "/again"),
            _visit(1, sent=False, failed=True),
            _visit(3, "/pre", sent=False),
            _visit(0, "/ok", iteration=1),
        ],
    )
    run.save(tmp_path)
    recording = SuiteRecording.load(tmp_path / "suite.jsonl")
    assert recording.tests == ["c", "a", "b", "skipped"]
    assert recording.outcomes == {"c": "passed", "a": "failed", "b": "failed", "skipped": "skipped"}
    assert [call.target for call in recording.calls] == ["/pre", "/main", "/extra", "/bad", "/again", "/pre", "/ok"]
    assert [call.test for call in recording.calls] == ["c", "c", "c", "a", "a", "skipped", "a"]
    assert recording.calls[0].answer_json == {"ok": True}
    assert json.loads((tmp_path / "checks.json").read_text())["a"] == [[0, 1], [0, 1], [1, 1]]
    cli.main(["reduce", "--recording", str(tmp_path / "suite.jsonl"), "--out", str(tmp_path)])
    assert (tmp_path / "cover.txt").read_text() == "c\n"


def test_repair_sees_missing_visits_and_changed_checks(tmp_path: Path) -> None:
    tests = ["postman#" + name for name in ("ok", "less", "jumped", "failed", "skipped", "iteration", "loop")]
    PostmanRun(tests, [*(_visit(i) for i in range(len(tests))), _visit(6)]).save(tmp_path)
    pick = PostmanRun(
        tests,
        [
            _visit(0),
            _visit(1, assertions=0),
            _visit(3, failed=True),
            _visit(4, sent=False),
            _visit(5, iteration=1),
            _visit(6),
        ],
    )
    report = tmp_path / "report.xml"
    pick.report(report, tmp_path / "checks.json")
    assert JUnitReport(report).red(tests, JUnitIds()) == set(tests[1:])


def test_cli_passes_data_and_environment_to_newman(
    original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: list[Any], input: bytes, capture_output: bool) -> subprocess.CompletedProcess[bytes]:
        assert command[0] == "node" and command[1].is_file() and capture_output
        assert json.loads(input) == {
            "collection": PostmanCollection(original, None).collection,
            "iterationCount": 2,
            "iterationData": "rows.csv",
            "environment": "local.json",
            "globals": "globals.json",
        }
        return subprocess.CompletedProcess(command, 0, json.dumps([_visit(0, "/")]).encode())

    monkeypatch.setattr(subprocess, "run", run)
    args = ["postman", "--collection", str(original), "--out", str(tmp_path), "--iterations", "2"]
    cli.main([*args, "--data", "rows.csv", "--environment", "local.json", "--globals", "globals.json"])
    assert SuiteRecording.load(tmp_path / "suite.jsonl").tests == PostmanCollection(original, None).tests[:1]


@pytest.mark.skipif(not shutil.which("node"), reason="Node is optional")
def test_reporter_takes_snapshots_before_newman_reuses_the_cursor(
    original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    module = tmp_path / "node_modules" / "newman"
    module.mkdir(parents=True)
    (module / "index.js").write_text("""
const { EventEmitter } = require("node:events")
exports.run = (options, done) => {
    const run = new EventEmitter()
    process.nextTick(() => {
        const cursor = { ref: "one", position: 0, iteration: 0 }
        run.emit("beforeItem", null, {cursor, item: {id: "main"}})
        const request = {method: "POST", body: {mode: "urlencoded", urlencoded: {all: () => [
            {key: "q", value: "a *"}, {key: "x", value: "1"}, {key: "q", value: "b"}, {key: "d", disabled: true}
        ]}}}
        const hop = {request: {method: "POST"}, response: {statusCode: 404}}
        for (const id of ["pre", "main", "extra"]) {
            hop.request.href = "http://localhost/" + id + "?x=1#fragment"
            run.emit("request", null, {cursor, item: {id}, request, history: {execution: {data: [hop]}},
                response: {stream: Buffer.from(id)}})
        }
        run.emit("assertion", null, {cursor, skipped: true})
        run.emit("assertion", null, {cursor})
        done(null, {run: {failures: [{cursor}]}})
    })
    return run
}
""")
    collection = PostmanCollection(original, None)
    run = collection.run()
    assert run.checks == {collection.tests[0]: [[0, 1]]}
    assert run.recording.outcomes == {collection.tests[0]: "failed"}
    assert run.recording.calls == [
        Call(collection.tests[0], "POST", f"/{name}?x=1", 404, b"q=a%20%2A&q=b&x=1", name.encode())
        for name in ("pre", "main", "extra")
    ]


def test_upload_keeps_the_answer_and_counts_missing_bodies_per_item() -> None:
    visit = _visit(0, "/upload", "/check")
    visit["calls"][0]["omitted"] = True
    run = PostmanRun(["upload", "other"], [visit, visit, _visit(1, "/data")])
    assert run.omitted == {"upload": 2}
    assert [call.target for call in run.recording.calls] == ["/upload", "/check", "/upload", "/check", "/data"]
    assert run.recording.calls[0].answer_json == {"ok": True}


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        (b"Error: Cannot find module 'newman'\nprivate", "npm install newman"),
        (b"could not load environment\n ENOENT private", "environment.*ENOENT"),
        (b"iteration data could not be loaded\nprivate", "iteration data"),
        (b"TypeError: private", "TypeError"),
    ],
)
def test_newman_errors_explain_the_failure_without_echoing_input(
    original: Path, monkeypatch: pytest.MonkeyPatch, stderr: bytes, expected: str
) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 1, b"", stderr))
    with pytest.raises(ValueError, match=expected) as error:
        PostmanCollection(original, None).run()
    assert "private" not in str(error.value)


@pytest.mark.parametrize("replay", [False, True])
def test_failed_postman_item_keeps_output_and_returns_failure(
    original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replay: bool
) -> None:
    test = PostmanCollection(original, None).tests[0]
    run = PostmanRun([test], [_visit(0, "/pets", failed=True)])
    monkeypatch.setattr(PostmanCollection, "run", lambda self, **kwargs: run)
    args = ["postman", "--collection", str(original)]
    report = tmp_path / "report.xml"
    if replay:
        kept = tmp_path / "kept"
        kept.write_text(test + "\n")
        checks = tmp_path / "checks.json"
        checks.write_text(json.dumps(run.checks))
        args.extend(["--kept", str(kept), "--checks", str(checks), "--report", str(report)])
    else:
        args.extend(["--out", str(tmp_path)])
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 1
    if replay:
        assert JUnitReport(report).red([test], JUnitIds()) == {test}
    else:
        assert SuiteRecording.load(tmp_path / "suite.jsonl").outcomes == {test: "failed"}
        assert json.loads((tmp_path / "checks.json").read_text()) == run.checks
