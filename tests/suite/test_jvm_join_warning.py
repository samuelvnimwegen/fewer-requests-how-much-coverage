import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests import cli
from lesstests.suite.jvm import Listener
from lesstests.suite.watch import SuiteJoin, Watch


@pytest.mark.parametrize("jvm,code", [(True, None), (False, None), (True, "0"), (True, "1")])
def test_join_warns_only_for_a_missing_jvm_build_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], jvm: bool, code: str | None
) -> None:
    """A complete first plan alone cannot prove that the build ran the next one."""
    if jvm:
        (tmp_path / "lesstests.jar").touch()
    if code:
        (tmp_path / "build.status").write_text(code + "\n")
    mark = {"test": "PeopleTests#list", "start_ns": 10, "end_ns": 20, "outcome": "passed"}
    call = {"ns": 15, "method": "GET", "target": "/people", "status": 200, "request_body": "", "answer_body": ""}
    (tmp_path / "marks.jsonl").write_text(json.dumps(mark) + "\n")
    (tmp_path / "exchanges.jsonl").write_text(json.dumps(call) + "\n")

    cli.main(["join", "--run", str(tmp_path)])

    output = capsys.readouterr()
    assert "1 tests (1 passed)" in output.out
    assert (tmp_path / "suite.jsonl").is_file()
    assert ("between JVM test plans" in output.err) is (jvm and code is None)


@pytest.mark.parametrize(
    ("files", "code", "warns"),
    [
        ({"pom.xml": "<modules><module>base</module><module>api</module></modules>"}, "1", True),
        ({"pom.xml": "<modules><module>base</module><module>api</module></modules>"}, "0", False),
        ({"pom.xml": "<!-- <module>base</module> --><artifactId>api</artifactId>"}, "1", False),
        ({"settings.gradle.kts": 'include(":base", ":api")', "build.gradle.kts": ""}, "1", True),
        ({"settings.gradle": "rootProject.name = 'api'", "build.gradle": "test { include '**/Api*' }"}, "1", False),
        ({"build.sbt": "lazy val api = project"}, "1", False),
        ({}, "1", True),
    ],
)
def test_join_says_that_a_red_build_can_leave_out_later_modules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    files: dict[str, str],
    code: str,
    warns: bool,
) -> None:
    """Requirement: Maven and Gradle stop at the first red module, and the marks cannot show what never ran."""
    monkeypatch.chdir(tmp_path)
    for name, text in files.items():
        Path(name).write_text(text)
    run = tmp_path / "run"
    run.mkdir()
    (run / "lesstests.jar").touch()
    (run / "build.status").write_text(code)
    mark = {"test": "BaseTest#math", "start_ns": 10, "end_ns": 20, "outcome": "failed" if code == "1" else "passed"}
    (run / "marks.jsonl").write_text(json.dumps(mark) + "\n")
    (run / "exchanges.jsonl").touch()
    cli.main(["join", "--run", "run"])
    assert ("later ones may not have run" in capsys.readouterr().err) is warns


@pytest.mark.parametrize("code", ["128", "137", "143", "not a code", ""])
def test_join_refuses_a_stopped_build_before_writing_a_suite(tmp_path: Path, code: str) -> None:
    (tmp_path / "lesstests.jar").touch()
    (tmp_path / "build.status").write_text(code)
    (tmp_path / "marks.jsonl").touch()
    (tmp_path / "exchanges.jsonl").touch()
    with pytest.raises(SystemExit, match="build.status"):
        cli.main(["join", "--run", str(tmp_path)])
    assert not (tmp_path / "suite.jsonl").exists()


@pytest.mark.parametrize("spring", [True, False])
def test_both_printed_commands_keep_the_build_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, spring: bool
) -> None:
    def serve(watch, ready):
        with watch:
            ready()

    monkeypatch.setattr(Watch, "serve", serve)
    monkeypatch.setattr(Listener, "build", lambda *args, **kwargs: None)
    folder = tmp_path / "job's run"
    folder.mkdir()
    status = folder / "build.status"
    status.write_text("0")
    options = ["--in-process"] if spring else ["--listen", "0", "--upstream", "1"]
    cli.main(["watch", "--runner", "junit", "--out", str(folder), *options])
    commands = capsys.readouterr().out.splitlines()[-2:]
    assert not status.exists()
    for executable, command in zip(["mvn", "gradlew"], commands, strict=True):
        binary = tmp_path / executable
        binary.write_text('#!/bin/sh\nexit "$CODE"\n')
        binary.chmod(0o700)
        for shell in ("sh", "bash", "zsh"):
            if not shutil.which(shell):
                continue
            for code in (0, 1, 137):
                env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", CODE=str(code))
                result = subprocess.run([shell, "-ec", command], cwd=tmp_path, env=env, check=False)
                assert result.returncode == code
                assert status.read_text() == f"{code}\n"
                if os.name == "posix":
                    assert status.stat().st_mode & 0o077 == 0


def test_join_distinguishes_retries_from_other_rows_of_the_same_method(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        ("JUnit#one", "first", "failed"),
        ("JUnit#one", "second", "passed"),
        ("JUnit#one", "first", "passed"),
        ("TestNG#two", "retry", "skipped"),
        ("TestNG#two", "data", "passed"),
        ("TestNG#two", "data", "passed"),
    ]
    with (tmp_path / "marks.jsonl").open("w") as marks, (tmp_path / "exchanges.jsonl").open("w") as calls:
        for i, (name, row, outcome) in enumerate(rows):
            mark = {"test": name, "row": row, "start_ns": i * 10, "end_ns": i * 10 + 5, "outcome": outcome}
            if name.startswith("JUnit"):
                mark["rows"] = []
            print(json.dumps(mark), file=marks)
            print(json.dumps({"ns": i * 10 + 1, "method": "GET", "target": f"/{i}", "status": 200}), file=calls)
    cli.main(["join", "--run", str(tmp_path)])
    output = capsys.readouterr()
    assert "cannot distinguish" not in output.err
    assert "2 from earlier attempts" in output.out
    head, *calls_saved = [json.loads(line) for line in (tmp_path / "suite.jsonl").read_text().splitlines()]
    assert [call["target"] for call in calls_saved] == ["/1", "/2", "/4", "/5"]
    assert head["unowned"] == 2


def test_a_pick_does_not_trust_a_request_of_a_failed_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Requirement: only the failed attempt of the first test reached /orders, so the pick needs the second test."""
    monkeypatch.chdir(tmp_path)
    rows = [("T#flaky", "failed", 0), ("T#stable", "passed", 0), ("T#flaky", "passed", 1), ("T#flaky", "passed", 1)]
    # Another fork can run the same test once more and starts its count again.
    rows.append(("T#flaky", "passed", 0))
    with Path("marks.jsonl").open("w") as marks, Path("exchanges.jsonl").open("w") as calls:
        for i, (name, outcome, attempt) in enumerate(rows):
            mark = {"test": name, "row": "data", "start_ns": i * 10, "end_ns": i * 10 + 5, "outcome": outcome}
            print(json.dumps(mark | ({"attempt": attempt} if attempt else {})), file=marks)
            for j, target in enumerate(["/orders"] * (i < 2) + ["/pets"] * (name == "T#flaky")):
                call = {"ns": i * 10 + 1 + j, "method": "GET", "target": target, "status": 200, "answer_body": ""}
                print(json.dumps(call), file=calls)
    cli.main(["join", "--run", "."])
    cli.main(["reduce", "--recording", "suite.jsonl", "--out", "pick"])
    assert Path("pick/cover.txt").read_text().split() == ["T#flaky", "T#stable"]
    assert "3 from earlier attempts" in capsys.readouterr().out
    assert SuiteJoin.read(Path("marks.jsonl")).again == ["T#flaky"]


@pytest.mark.parametrize("clean_first", [False, True])
def test_an_attempt_in_one_jvm_does_not_replace_the_test_in_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], clean_first: bool
) -> None:
    """Requirement: a class that runs in two builds keeps the requests of both, also if one of them runs it again."""
    monkeypatch.chdir(tmp_path)
    flaky = [("T#pets", "failed", 0, "a", ["/v1", "/pets"]), ("T#pets", "passed", 1, "a", ["/v1", "/pets"])]
    clean = [("T#pets", "passed", 0, "b", ["/v2", "/pets"])]
    rows = [*(clean + flaky if clean_first else flaky + clean), ("U#all", "passed", 0, "a", ["/v1", "/pets", "/u"])]
    with Path("marks.jsonl").open("w") as marks, Path("exchanges.jsonl").open("w") as calls:
        for i, (name, outcome, attempt, jvm, targets) in enumerate(rows):
            mark = {"test": name, "row": "data", "start_ns": i * 10, "end_ns": i * 10 + 5, "outcome": outcome}
            print(json.dumps(mark | {"jvm": jvm} | ({"attempt": attempt} if attempt else {})), file=marks)
            for j, target in enumerate(targets):
                call = {"ns": i * 10 + 1 + j, "method": "GET", "target": target, "status": 200, "answer_body": ""}
                print(json.dumps(call), file=calls)
    cli.main(["join", "--run", "."])
    cli.main(["reduce", "--recording", "suite.jsonl", "--out", "pick"])
    assert Path("pick/cover.txt").read_text().split() == ["T#pets", "U#all"]
    assert "2 from earlier attempts" in capsys.readouterr().out


def test_old_jvm_marks_warn_once_and_keep_all_rows(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "lesstests.jar").touch()
    (tmp_path / "build.status").write_text("0")
    with (tmp_path / "marks.jsonl").open("w") as marks, (tmp_path / "exchanges.jsonl").open("w") as calls:
        for i, name in enumerate(["A#a", "A#a", "A#a", "B#b", "B#b", "C#c"]):
            mark = {"test": name, "start_ns": i * 10, "end_ns": i * 10 + 5, "outcome": "passed"}
            print(json.dumps(mark), file=marks)
            print(json.dumps({"ns": i * 10 + 1, "method": "GET", "target": f"/{i}", "status": 200}), file=calls)
    cli.main(["join", "--run", str(tmp_path)])
    output = capsys.readouterr()
    assert output.err.count("cannot distinguish") == 1
    assert "2 tests" in output.err
    assert "6 requests with a test" in output.out


def test_join_counts_only_answered_retries_on_the_sending_worker(tmp_path: Path) -> None:
    marks = tmp_path / "marks.jsonl"
    name = "test.py::test_api[x#1]"
    with marks.open("w") as file:
        for i, test in enumerate((name, "Other#case", name)):
            start = 10 if i != 2 else 30
            row = dict(test=test, start_ns=start, end_ns=start + 5, outcome="passed", worker=f"gw{i % 2}")
            print(json.dumps(row), file=file)
    with (tmp_path / "exchanges.jsonl").open("w") as file:
        for i, worker in enumerate(("gw0", "gw1", "gw0")):
            call = dict(worker=worker, sent_ns=11, ns=31, method="GET", target=f"/{i}", status=200)
            if i == 2:
                call["error"] = "stopped"
            print(json.dumps(call), file=file)
    join = SuiteJoin.read(marks)
    recording = join.run_folder(tmp_path)
    assert [(call.test, call.target) for call in recording.calls] == [("Other#case", "/1")]
    assert (join.ambiguous, join.retried, join.unanswered, join.unowned) == (0, 1, 1, 1)
