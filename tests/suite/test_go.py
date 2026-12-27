import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TextIO

import pytest

from lesstests import suite
from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.go import GoTests


def _events(*events: tuple[str, str]) -> list[str]:
    return [json.dumps({"Action": action, "Test": name, "Package": "pets"}) for name, action in events]


def test_go_selects_whole_paths_and_escapes_regexp_and_alternation() -> None:
    tests = GoTests(["go#TestPets/a+b/猫|[0]", "go#TestMore/x.y", "go#TestMore/dup#01"])
    assert tests.pattern == r"^TestPets$/^a\+b$/^猫\|\[0\]$|^TestMore$/^x\.y$|^TestMore$/^dup\#01$"


def test_go_maps_leaf_results_and_skips_to_the_existing_repair_report(tmp_path: Path) -> None:
    ids = ["go#TestPets/a&b", "go#TestPets/other", "go#TestMore"]
    events = _events(
        ("TestPets", "run"),
        ("TestPets/a&b", "run"),
        ("TestPets/a&b", "pass"),
        ("TestPets/other", "run"),
        ("TestPets/other", "pause"),
        ("TestPets/other", "cont"),
        ("TestPets/other", "fail"),
        ("TestPets", "fail"),
        ("TestMore", "run"),
        ("TestMore", "skip"),
        ("", "fail"),
    )
    path = tmp_path / "report.xml"
    GoTests(ids).report(events, 1, path)
    assert JUnitReport(path).red(ids, JUnitIds()) == set(ids[1:])


@pytest.mark.parametrize("ids", [[], ["go#TestA", "go#TestA"], ["go#"], ["TestA"], ["go#TestA", "go#TestA/b"]])
def test_go_rejects_empty_mixed_or_ambiguous_lists(ids: list[str]) -> None:
    with pytest.raises(ValueError):
        GoTests(ids)


@pytest.mark.parametrize(
    ("events", "code"),
    [
        ([("TestA", "run"), ("TestA", "pass"), ("", "pass")], 0),
        ([("TestA/x", "run"), ("TestA/x", "pass"), ("TestA/x/y", "run"), ("", "pass")], 0),
        ([("TestA/x", "run"), ("TestA/x", "pass"), ("TestA/x", "pass"), ("", "pass")], 0),
        ([("TestA/x", "run"), ("TestA/x", "pass"), ("", "fail")], 1),
        ([("TestA/x", "run"), ("TestA/x", "pass"), ("TestA", "fail"), ("", "pass")], 0),
        ([("TestA/x", "run"), ("TestA/x", "pass")], 0),
        ([("TestA/x", "run"), ("TestA/x", "fail"), ("", "pass")], 0),
        ([("TestA/x", "run"), ("TestA/x", "pass"), ("", "pass")], 1),
    ],
)
def test_go_never_publishes_an_incomplete_or_unexpected_run(
    tmp_path: Path, events: list[tuple[str, str]], code: int
) -> None:
    path = tmp_path / "report.xml"
    with pytest.raises(ValueError):
        GoTests(["go#TestA/x"]).report(_events(*events), code, path)
    assert not path.exists()


def test_go_install_uses_the_package_and_never_replaces_a_file(tmp_path: Path) -> None:
    path = tmp_path / "lesstests_test.go"
    GoTests.install("pets_test", path)
    assert "package pets_test\n" in path.read_text()
    with pytest.raises(FileExistsError):
        GoTests.install("other", path)
    with pytest.raises(ValueError):
        GoTests.install("pets\npackage other", tmp_path / "other.go")


@pytest.mark.parametrize("name", ["lesstests_test.go", "serial.go"])
def test_go_files_use_no_name_added_to_the_language_after_go_1_17(name: str) -> None:
    source = (Path(suite.__file__).with_name("plugin") / name).read_text(encoding="utf-8")
    code = re.sub(r"//.*", "", source)
    assert not re.findall(r"\b(?:any|comparable|min|max|clear)\b", code)


@pytest.mark.parametrize("mode", ["record", "rerun"])
def test_an_old_go_command_gets_the_needed_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    def run(command: list[str], *, stdout: TextIO, **_: object) -> subprocess.CompletedProcess[bytes]:
        # Go 1.16.15 passes the unknown flag on to the test binary.
        output = "flag provided but not defined: -shuffle\n"
        stdout.write(json.dumps({"Action": "output", "Package": "old", "Output": output}) + "\n")
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(subprocess, "run", run)
    path = tmp_path / "out"
    with pytest.raises(ValueError, match=r"Go 1\.18 or newer"):
        if mode == "record":
            GoTests.record(path, ".")
        else:
            GoTests(["go#TestA"]).run(path)
    assert not path.exists()


def test_a_different_list_names_the_go_version_that_can_select_several_subtests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: Go 1.17 reads the bar between two paths as part of one name and runs one of them."""

    def run(command: list[str], *, env: dict[str, str], **_: object) -> subprocess.CompletedProcess[bytes]:
        Path(env["LESSTESTS_GO_PICK"]).with_suffix(".seen").write_text("TestA/one\n")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match=r"Use Go 1\.18 or newer"):
        GoTests(["go#TestA/one", "go#TestA/two"]).run(tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go compiler")
@pytest.mark.parametrize("version", ["1.9", "1.13", "1.17"])
def test_go_hook_works_in_a_module_with_an_old_go_directive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOWORK", "off")
    (tmp_path / "go.mod").write_text(f"module pets\n\ngo {version}\n")
    GoTests.install("pets", tmp_path / "lesstests_test.go")
    (tmp_path / "api_test.go").write_text("""
package pets
import ("testing";"net/http";"net/http/httptest")
func TestPets(t *testing.T) {
    t.Parallel()
    defer lessTests(t)()
    lessTestsServeHTTP(t, http.NotFoundHandler(), httptest.NewRecorder(), httptest.NewRequest("GET", "/", nil))
}
""")
    path, report = tmp_path / "suite.jsonl", tmp_path / "report.xml"
    GoTests.record(path, ".", serial=[])
    assert json.loads(path.read_text().splitlines()[0])["request_count"] == 1
    GoTests(["go#TestPets"]).run(report, serial=[])
    assert JUnitReport(report).red(["go#TestPets"], JUnitIds()) == set()


def _stopped(monkeypatch: pytest.MonkeyPatch, seen: str, *events: tuple[str, str], code: int = 1) -> None:
    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        Path(env["LESSTESTS_GO_PICK"]).with_suffix(".seen").write_text(seen)
        stdout.write("\n".join(_events(*events)))
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(subprocess, "run", run)


def test_a_panic_counts_the_tests_that_never_ran_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    events = [("TestA", "run"), ("TestA", "pass"), ("TestB", "run"), ("TestB", "fail"), ("", "fail")]
    _stopped(monkeypatch, "TestA\nTestB\n", *events)
    ids, path = ["go#TestA", "go#TestB", "go#TestC"], tmp_path / "report.xml"
    assert GoTests(ids).run(path) == 1
    assert JUnitReport(path).red(ids, JUnitIds(), strict=True) == set(ids[1:])
    assert "TestB failed and Go stopped there. 1 later test did not run" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("seen", "events", "code"),
    [
        ("TestA\n", [("TestA", "run"), ("TestA", "pass"), ("", "pass")], 0),
        ("TestA\n", [("TestA", "run"), ("TestA", "pass"), ("", "fail")], 1),
        ("TestA\n", [("TestA", "run"), ("", "fail")], 1),
        ("TestB\n", [("TestB", "run"), ("TestB", "fail"), ("", "fail")], 1),
        ("TestA\n", [("TestA", "run"), ("TestA", "fail"), ("TestB", "run"), ("TestB", "pass"), ("", "fail")], 1),
        ("TestA\nTestB\n", [("TestA", "run"), ("TestA", "fail"), ("TestB", "run"), ("TestB", "pass"), ("", "fail")], 1),
        ("", [("", "fail")], 1),
    ],
)
def test_a_short_run_without_a_failure_at_its_end_has_no_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seen: str, events: list[tuple[str, str]], code: int
) -> None:
    _stopped(monkeypatch, seen, *events, code=code)
    path = tmp_path / "report.xml"
    with pytest.raises(ValueError):
        GoTests(["go#TestA", "go#TestB", "go#TestC"]).run(path)
    assert not path.exists()


def _pair(*names: str) -> list[tuple[str, str]]:
    rows = [("TestA", "run")]
    for name in names:
        rows += [(name, "run"), (name, "pass")]
    return [*rows, ("TestA", "pass")]


def test_go_can_change_the_order_of_subtests_from_a_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    events = [*_pair("TestA/y", "TestA/x"), ("TestB", "run"), ("TestB", "pass"), ("", "pass")]
    _stopped(monkeypatch, "TestA/y\nTestA/x\nTestB\n", *events, code=0)
    ids, path = ["go#TestA/x", "go#TestA/y", "go#TestB"], tmp_path / "report.xml"
    assert GoTests(ids).run(path) == 0
    assert JUnitReport(path).red(ids, JUnitIds(), strict=True) == set()
    assert "Go ran the subtests of TestA in another order" in capsys.readouterr().out


def test_a_panic_in_a_table_from_a_map_still_gives_a_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events = [("TestA", "run"), ("TestA/y", "run"), ("TestA/y", "fail"), ("TestA", "fail"), ("", "fail")]
    _stopped(monkeypatch, "TestA/y\n", *events)
    ids, path = ["go#TestA/x", "go#TestA/y", "go#TestB"], tmp_path / "report.xml"
    assert GoTests(ids).run(path) == 1
    assert JUnitReport(path).red(ids, JUnitIds(), strict=True) == set(ids)


@pytest.mark.parametrize(
    ("seen", "events"),
    [
        ("TestA/y\nTestA/x\n", [*_pair("TestA/y", "TestA/x"), ("", "pass")]),
        ("TestA/y\nTestA/y\nTestB\n", [*_pair("TestA/y"), ("TestB", "run"), ("TestB", "pass"), ("", "pass")]),
        (
            "TestB\nTestA/x\nTestA/y\n",
            [("TestB", "run"), ("TestB", "pass"), *_pair("TestA/x", "TestA/y"), ("", "pass")],
        ),
        (
            "TestA/y\nTestA/x\nTestB\n",
            [
                ("TestA/x", "pause"),
                *_pair("TestA/y", "TestA/x"),
                ("TestB", "run"),
                ("TestB", "pass"),
                ("", "pass"),
            ],
        ),
    ],
    ids=["missing", "twice", "top level", "parallel"],
)
def test_only_the_order_of_subtests_may_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seen: str, events: list[tuple[str, str]]
) -> None:
    _stopped(monkeypatch, seen, *events, code=0)
    path = tmp_path / "report.xml"
    with pytest.raises(ValueError):
        GoTests(["go#TestA/x", "go#TestA/y", "go#TestB"]).run(path)
    assert not path.exists()


@pytest.mark.skipif(shutil.which("go") is None, reason="needs the Go compiler")
def test_repair_adds_the_test_that_prevents_a_go_panic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.repair.suite_repair import AloneStudy, Scope

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOWORK", "off")
    (tmp_path / "go.mod").write_text("module pets\n\ngo 1.13\n")
    GoTests.install("pets", tmp_path / "lesstests_test.go")
    (tmp_path / "api_test.go").write_text("""
package pets
import "testing"
var pets map[string]int
func TestOther(t *testing.T) { defer lessTests(t)() }
func TestSetup(t *testing.T) { defer lessTests(t)(); pets = map[string]int{} }
func TestAdd(t *testing.T) { t.Run("x", func(t *testing.T) { defer lessTests(t)(); pets["cat"] = 1 }) }
func TestLast(t *testing.T) { defer lessTests(t)() }
""")
    order = ["go#TestOther", "go#TestSetup", "go#TestAdd/x", "go#TestLast"]

    def run(tests: list[str]) -> set[str] | None:
        path = tmp_path / "report.xml"
        path.unlink(missing_ok=True)
        GoTests(tests).run(path)
        return JUnitReport(path).red(tests, JUnitIds())

    summary = AloneStudy(order, order[2:], Scope(None), run).repair(tmp_path / "checked")
    assert summary["green"] and summary["red_alone"] == ["go#TestAdd/x", "go#TestLast"]
    assert (tmp_path / "checked/repaired.txt").read_text().splitlines() == order[1:]


def test_go_supports_slashes_inside_a_sibling_name(tmp_path: Path) -> None:
    ids = ["go#TestStatus/error/status", "go#TestStatus/error/status/3.14"]
    events = _events(
        ("TestStatus", "run"),
        ("TestStatus/error/status", "run"),
        ("TestStatus/error/status", "pass"),
        ("TestStatus/error/status/3.14", "run"),
        ("TestStatus/error/status/3.14", "pass"),
        ("TestStatus/error/status/other", "run"),
        ("TestStatus/error/status/other", "skip"),
        ("TestStatus", "pass"),
        ("", "pass"),
    )
    path = tmp_path / "report.xml"
    GoTests(ids).report(events, 0, path)
    assert JUnitReport(path).red(ids, JUnitIds()) == set()


@pytest.mark.parametrize("seen", [None, "TestA\n", "TestB\nTestA\n", "TestA\nTestB\n"])
def test_go_rerun_checks_body_order_even_if_the_json_names_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seen: str | None
) -> None:
    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        assert command == [
            "go",
            "test",
            "-json",
            "-count=1",
            "-parallel=1",
            "-shuffle=off",
            "-run",
            "^TestA$|^TestB$",
            ".",
        ]
        assert "LESSTESTS_CONTROL_PORT" not in env
        pick = Path(env["LESSTESTS_GO_PICK"])
        assert pick.read_text() == "\nTestA\nTestB\n"
        if seen is not None:
            pick.with_suffix(".seen").write_text(seen)
        rows = _events(("TestA", "run"), ("TestA", "pass"), ("TestB", "run"), ("TestB", "pass"), ("", "pass"))
        stdout.write("\n".join(rows))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("LESSTESTS_CONTROL_PORT", "1")
    path = tmp_path / "report.xml"
    tests = GoTests(["go#TestA", "go#TestB"])
    if seen == "TestA\nTestB\n":
        tests.run(path)
        assert path.is_file()
    else:
        with pytest.raises(ValueError, match="order"):
            tests.run(path)
        assert not path.exists()


def test_direct_go_uses_named_dispatches_and_final_go_outcomes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lesstests.suite.layout import Call, SuiteRecording

    ids = ["go#TestPets/one", "go#TestPets/two"]
    call = Call(ids[0], "POST", "/pets?a=b%20c", 201, b"pet", b"added")

    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        assert command[-3:] == ["-run", "^TestPets$", "."]
        assert "LESSTESTS_CONTROL_PORT" not in env and "LESSTESTS_GO_PICK" not in env
        rows = [{"start": ids[0]}, call.to_dict(), call.to_dict(), {"start": ids[1]}]
        Path(env["LESSTESTS_GO_RECORD"]).write_text("".join(json.dumps(row) + "\n" for row in rows))
        events = _events(
            ("TestPets", "run"),
            ("TestPets/one", "run"),
            ("TestPets/one", "pass"),
            ("TestPets/two", "run"),
            ("TestPets/two", "skip"),
            ("TestPets", "pass"),
            ("", "pass"),
        )
        stdout.write("\n".join(events))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("LESSTESTS_CONTROL_PORT", "1")
    monkeypatch.setenv("LESSTESTS_GO_PICK", "stale")
    path = tmp_path / "run/suite.jsonl"
    GoTests.record(path, "^TestPets$")
    assert json.loads(path.read_text().splitlines()[0])["request_count"] == 2
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    assert SuiteRecording.load(path) == SuiteRecording(
        ids, dict(zip(ids, ["passed", "skipped"], strict=True)), [call, call]
    )
    with pytest.raises(FileExistsError):
        GoTests.record(path, "^TestPets$")


@pytest.mark.parametrize("problem", ["parallel", "unmarked", "duplicate", "crash", "empty"])
def test_direct_go_refuses_partial_or_ambiguous_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        mark = {"start": "go#TestA"}
        call = {
            "test": "go#TestB" if problem == "unmarked" else "go#TestA",
            "method": "GET",
            "target": "/",
            "status": 200,
        }
        rows = [mark, call] if problem != "empty" else [mark]
        if problem == "duplicate":
            rows.append(mark)
        Path(env["LESSTESTS_GO_RECORD"]).write_text("".join(json.dumps(row) + "\n" for row in rows))
        events = _events(("TestA", "run"), ("TestA", "pass"), ("", "pass"))
        if problem == "parallel":
            events[1:1] = _events(("TestA", "pause"), ("TestA", "cont"))
        if problem == "crash":
            events.pop()
        stdout.write("\n".join(events))
        return subprocess.CompletedProcess(command, int(problem == "crash"))

    monkeypatch.setattr(subprocess, "run", run)
    path = tmp_path / "suite.jsonl"
    with pytest.raises(ValueError) as error:
        GoTests.record(path, ".")
    if problem == "duplicate":
        assert "TestA" in str(error.value)
        assert "defer lessTests(t)() once" in str(error.value)
    assert not path.exists()


@pytest.mark.skipif(shutil.which("go") is None, reason="needs Go for the live httptest recorder")
def test_go_handler_runs_once_per_request_and_rejects_parallel_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from lesstests.suite.layout import Call, SuiteRecording

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOWORK", "off")
    (tmp_path / "go.mod").write_text("module pets\n\ngo 1.19\n")
    GoTests.install("pets", tmp_path / "lesstests_test.go")
    (tmp_path / "api_test.go").write_text(r"""
package pets
import (
    "io"
    "net/http"
    "net/http/httptest"
    "strings"
    "testing"
)
func TestPets(t *testing.T) {
    t.Run("cats/a+b", func(t *testing.T) {
        defer lessTests(t)()
        count := 0
        handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
            count++
            body, err := io.ReadAll(r.Body)
            if err != nil || string(body) != "cat" { t.Fatal("wrong upload") }
            w.WriteHeader(201)
            w.Write(body)
        })
        for i:=0; i<2; i++ {
            w := httptest.NewRecorder()
            req := httptest.NewRequest("POST", "http://example.test/a%2Fb?q=1&q=2", strings.NewReader("cat"))
            req.Header.Set("Authorization", "keep-out")
            lessTestsServeHTTP(t,handler,w,req)
            if w.Code != 201 || w.Body.String() != "cat" { t.Fatal("response was changed") }
        }
        if count != 2 {t.Fatal(count)}
    })
}
func TestOverlap(t *testing.T) {
    t.Parallel()
    defer lessTests(t)()
    lessTestsServeHTTP(t, http.NotFoundHandler(), httptest.NewRecorder(), httptest.NewRequest("GET", "/", nil))
}
""")
    path = tmp_path / "suite.jsonl"
    GoTests.record(path, "^TestPets$")
    name = "go#TestPets/cats/a+b"
    call = Call(name, "POST", "/a%2Fb?q=1&q=2", 201, b"cat", b"cat")
    assert SuiteRecording.load(path) == SuiteRecording([name], {name: "passed"}, [call, call])
    assert "keep-out" not in path.read_text()
    report = tmp_path / "report.xml"
    GoTests([name]).run(report)
    assert JUnitReport(report).red([name], JUnitIds()) == set()
    with pytest.raises(ValueError, match="t.Parallel.*--serial"):
        GoTests.record(tmp_path / "bad.jsonl", "^TestOverlap$")
    assert not (tmp_path / "bad.jsonl").exists()

    before = (tmp_path / "api_test.go").read_bytes()
    serial = tmp_path / "serial.jsonl"
    GoTests.record(serial, "^TestOverlap$", serial=[])
    assert SuiteRecording.load(serial).tests == ["go#TestOverlap"]
    GoTests(["go#TestOverlap"]).run(report, serial=[])
    assert not JUnitReport(report).red(["go#TestOverlap"], JUnitIds())
    assert (tmp_path / "api_test.go").read_bytes() == before
    (tmp_path / "api_test.go").write_bytes(before.replace(b"t.Parallel()", b"t.Parallel() // keep"))
    with pytest.raises(ValueError, match="t.Parallel"):
        GoTests.record(tmp_path / "residual.jsonl", "^TestOverlap$", serial=[])
    with pytest.raises(ValueError, match="t.Parallel"):
        GoTests(["go#TestOverlap"]).run(tmp_path / "residual.xml", serial=[])


@pytest.mark.skipif(shutil.which("go") is None, reason="uses the Go parser")
def test_go_serial_only_removes_standalone_statements(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOWORK", "off")
    (tmp_path / "go.mod").write_text("module pets\n\ngo 1.19\n")
    helper = tmp_path / "helper.go"
    source = """package pets
func check(other *T) {
    /*
    other.Parallel()
    */
    _ = `
    other.Parallel()
    `
    if true { other.Parallel() }
    other.Parallel() // keep
    other.Parallel()
}
"""
    helper.write_text(source)
    overlay = tmp_path / "overlay.json"
    GoTests._overlay(overlay, [helper])
    changed = json.loads(overlay.read_text())["Replace"]
    assert list(changed) == [str(helper)]
    assert Path(changed[str(helper)]).read_text() == source.replace("    other.Parallel()\n}", "\n}")
    assert helper.read_text() == source


def test_failed_go_replay_keeps_the_report_and_returns_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from lesstests.suite.go import main

    def run(
        command: list[str], *, env: dict[str, str], stdout: TextIO, check: bool
    ) -> subprocess.CompletedProcess[bytes]:
        Path(env["LESSTESTS_GO_PICK"]).with_suffix(".seen").write_text("TestPets\n")
        stdout.write("\n".join(_events(("TestPets", "run"), ("TestPets", "fail"), ("", "fail"))))
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(subprocess, "run", run)
    kept, report = tmp_path / "pick", tmp_path / "report.xml"
    kept.write_text("go#TestPets\n")
    monkeypatch.setattr(sys, "argv", ["go", "--file", str(kept), "--report", str(report)])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert JUnitReport(report).red(["go#TestPets"], JUnitIds()) == {"go#TestPets"}


def test_go_rejects_a_multiline_test_name() -> None:
    with pytest.raises(ValueError):
        GoTests(["go#TestPets/one\ntwo"])
