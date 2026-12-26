import json
import shutil
import subprocess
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
""")
    path = tmp_path / "suite.jsonl"
    GoTests.record(path, ".")
    suite = SuiteRecording.load(path)
    assert suite.unanswered == 1
    assert suite.outcomes == {"go#TestPanic": "passed", "go#TestAnswered": "passed"}
    assert [call.status for call in suite.by_test["go#TestAnswered"]] == [404]
    assert suite.by_test["go#TestPanic"] == [Call("go#TestPanic", "POST", "/pets?id=7", None, b"sent")]
