import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TextIO

import pytest

from lesstests.suite.go import GoTests
from lesstests.suite.layout import Call, SuiteRecording
from tests.suite.test_go import _events


@pytest.mark.parametrize("marked", [False, True])
def test_unanswered_handler_still_needs_a_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], marked: bool
) -> None:
    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        rows = [
            {"start": "go#TestPanic"},
            {
                "test": "go#TestPanic" if marked else "go#Other",
                "error": "no response",
                "method": "POST",
                "target": "/pets",
            },
        ]
        Path(env["LESSTESTS_GO_RECORD"]).write_text("".join(json.dumps(row) + "\n" for row in rows))
        stdout.write("\n".join(_events(("TestPanic", "run"), ("TestPanic", "pass"), ("", "pass"))))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    path = tmp_path / "suite.jsonl"
    if not marked:
        with pytest.raises(ValueError, match="marked tests"):
            GoTests.record(path, ".")
        assert not path.exists()
        return
    GoTests.record(path, ".")
    suite = SuiteRecording.load(path)
    assert suite.outcomes == {"go#TestPanic": "passed"}
    assert suite.calls == [Call("go#TestPanic", "POST", "/pets", None)]
    assert suite.unanswered == 1
    assert "1 with no answer" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go compiler")
def test_recover_sees_the_same_panic_and_only_normal_returns_have_a_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOWORK", "off")
    (tmp_path / "go.mod").write_text("module pets\n\ngo 1.19\n")
    GoTests.install("pets", tmp_path / "lesstests_test.go")
    (tmp_path / "api_test.go").write_text("""
package pets
import ("testing";"net/http";"net/http/httptest";"strings")
func TestPanic(t *testing.T) {
    defer lessTests(t)()
    defer func(){ if recover() != http.ErrAbortHandler { t.Fatal("wrong panic") } }()
    handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request){panic(http.ErrAbortHandler)})
    req := httptest.NewRequest("POST", "/pets?id=7", strings.NewReader("sent"))
    lessTestsServeHTTP(t,handler,httptest.NewRecorder(),req)
}
func TestAnswered(t *testing.T) {
    defer lessTests(t)()
    lessTestsServeHTTP(t,http.NotFoundHandler(),httptest.NewRecorder(),httptest.NewRequest("GET","/pets",nil))
}
type refuses struct{ testing.TB }
func (refuses) Fatal(...interface{}) { panic("refused") }
func TestSameRecorder(t *testing.T) {
    defer lessTests(t)()
    defer func(){ if recover() != "refused" { t.Fatal("The second answer would hold the first one") } }()
    w := httptest.NewRecorder()
    lessTestsServeHTTP(t,http.NotFoundHandler(),w,httptest.NewRequest("GET","/first",nil))
    lessTestsServeHTTP(refuses{t},http.NotFoundHandler(),w,httptest.NewRequest("GET","/second",nil))
}
""")
    path = tmp_path / "suite.jsonl"
    GoTests.record(path, ".")
    suite = SuiteRecording.load(path)
    assert suite.unanswered == 1
    assert suite.outcomes == {"go#TestPanic": "passed", "go#TestAnswered": "passed", "go#TestSameRecorder": "passed"}
    assert [call.target for call in suite.by_test["go#TestSameRecorder"]] == ["/first"]
    assert [call.status for call in suite.by_test["go#TestAnswered"]] == [404]
    assert suite.by_test["go#TestPanic"] == [Call("go#TestPanic", "POST", "/pets?id=7", None, b"sent")]


@pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go compiler")
def test_every_end_of_a_go_test_reaches_the_control_port(tmp_path: Path) -> None:
    """Requirement: Go runs a cleanup before it marks a test with a panic as failed."""
    (tmp_path / "go.mod").write_text("module pets\n\ngo 1.19\n")
    GoTests.install("pets", tmp_path / "lesstests_test.go")
    ends = {"TestPass": "", "TestFail": "t.Fail()", "TestSkip": "t.Skip()", "TestPanic": "panic(1)"}
    bodies = "".join(f"func {name}(t *testing.T) {{\n defer lessTests(t)()\n {end}\n}}\n" for name, end in ends.items())
    (tmp_path / "api_test.go").write_text('package pets\nimport "testing"\n' + bodies)
    marks: list[tuple[str, str]] = []

    class Control(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            marks.append((self.path, self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.send_response(204)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Control) as server:
        threading.Thread(target=server.serve_forever).start()
        env = dict(os.environ, GOWORK="off", LESSTESTS_CONTROL_PORT=str(server.server_port))
        done = subprocess.run(["go", "test", "."], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)
        server.shutdown()
    assert "panic: 1" in done.stdout
    seen = ["passed", "failed", "skipped", "failed"]
    expected = [(f"/{event}", f"go#{name}") for name, end in zip(ends, seen, strict=True) for event in ("start", end)]
    assert marks == expected
