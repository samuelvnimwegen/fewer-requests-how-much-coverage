import os
import shutil
import stat
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from lesstests import cli
from lesstests.suite.jvm import SUPPORT, Listener
from lesstests.suite.watch import SuiteJoin

HARNESS = """
package lesstests;

import java.util.List;
import java.util.stream.IntStream;

public class Engine {
    public static class Value {
        final Object value;
        Value(Object value) { this.value = value; }
        public Object getValue() { return value; }
    }
    public static class Call {
        final String uri;
        Value status;
        volatile byte[] _byteContent;
        Object responseChannel;
        Call(String uri) { this.uri = uri; KtorCalls.start(this); }
        public Call getCall() { return this; }
        public Call getRequest() { return this; }
        public Call getResponse() { return this; }
        public Value getMethod() { return new Value("POST"); }
        public String getUri() { return uri; }
        public Value status() { return status; }
        Call upload() {
            KtorCalls.upload(this);
            return this;
        }
        Call answer(int code, String text) {
            status = new Value(code);
            responseChannel = new io.ktor.utils.io.Channel();
            _byteContent = text == null ? null : text.getBytes();
            KtorCalls.answered(this);
            return this;
        }
    }

    static void test(String name, Runnable body) {
        SuiteMark mark = new SuiteMark();
        mark.test = "Api#" + name;
        body.run();
        mark.end = SuiteMark.now();
        mark.write();
    }

    public static void main(String[] args) {
        SuiteMark.afterTest = KtorCalls::flush;
        SuiteMark.begin();
        test("kinds", () -> {
            new Call("/ok?q=%2F").answer(200, "made");
            new Call("/thrown").status = new Value(200);
            new Call("/cut").answer(200, null);
            new Call("/upload").upload().answer(201, "");
        });
        for (String name : List.of("a", "b")) {
            test(name, () -> IntStream.range(0, 200).parallel().forEach(
                    n -> new Call("/" + name).answer(200, name + n)));
        }
        SuiteMark.finish();
    }
}
"""


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_ktor_calls_keep_their_owner_across_threads_and_mark_what_is_missing(tmp_path: Path) -> None:
    sources = [tmp_path / "Engine.java", tmp_path / "Channel.java"]
    sources[0].write_text(HARNESS)
    sources[1].write_text("package io.ktor.utils.io; public class Channel {}")
    support = [SUPPORT / f"{name}.java" for name in ("SuiteMark", "SpringCalls", "KtorCalls")]
    subprocess.run(["javac", "-proc:none", "-d", tmp_path, *support, *sources], check=True)
    marks = tmp_path / "marks.jsonl"
    result = subprocess.run(
        ["java", "-cp", tmp_path, "lesstests.Engine"],
        env={**os.environ, "LESSTESTS_MARKS": str(marks)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stderr.count("incomplete HTTP body") == 2
    exchanges = tmp_path / "exchanges.jsonl"
    assert stat.S_IMODE(exchanges.stat().st_mode) == 0o600
    join = SuiteJoin.read(marks)
    calls = join.run_folder(tmp_path).calls
    ok, thrown, cut, upload = (call for call in calls if call.test == "Api#kinds")
    assert (ok.target, ok.status, ok.request_body, ok.answer_body) == ("/ok?q=%2F", 200, b"", b"made")
    assert (thrown.target, thrown.status) == ("/thrown", None)
    assert (cut.status, cut.answer_body) == (200, b"")
    assert (upload.status, upload.incomplete_upload, ok.incomplete_upload) == (201, True, False)
    assert (join.unanswered, join.incomplete, join.unowned) == (1, 2, 0)
    for name in ("a", "b"):
        owned = [call for call in calls if call.test == f"Api#{name}"]
        assert {call.target for call in owned} == {f"/{name}"}
        assert {call.answer_body for call in owned} == {f"{name}{n}".encode() for n in range(200)}


def test_ktor_jar_carries_the_newest_asm_of_the_kotlin_compiler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GRADLE_USER_HOME", str(tmp_path / "gradle"))
    cache = tmp_path / "gradle/caches/modules-2/files-2.1"
    launcher = cache / "org.junit.platform/junit-platform-launcher/1.10/hash/launcher.jar"
    launcher.parent.mkdir(parents=True)
    launcher.touch()
    asm = "org/jetbrains/org/objectweb/asm"
    command = ["watch", "--runner", "junit", "--in-process", "ktor", "--out", str(tmp_path / "run")]
    with pytest.raises(SystemExit):
        cli.main(command)
    assert "Kotlin compiler" in capsys.readouterr().err
    for version in ("1.9.20", "2.1.21"):
        jar = cache / f"org.jetbrains.kotlin/kotlin-compiler-embeddable/{version}/hash"
        jar.mkdir(parents=True)
        with ZipFile(jar / f"kotlin-compiler-embeddable-{version}.jar", "w") as archive:
            archive.writestr(f"{asm}/ClassReader.class", version)
            archive.writestr(f"{asm}/SymbolTable$Entry.class", version)
            archive.writestr(f"{asm}/tree/ClassNode.class", version)

    def compile_agent(args: list[str], check: bool) -> subprocess.CompletedProcess[str]:
        names = {Path(file).name for file in args}
        assert {"KtorAgent.java", "KtorCalls.java", "SpringCalls.java"} <= names
        assert "SpringAgent.java" not in names
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", compile_agent)
    cli.main(command)
    assert "-javaagent:" in capsys.readouterr().out
    with ZipFile(tmp_path / "run/lesstests.jar") as archive:
        assert b"Premain-Class: lesstests.KtorAgent\n" in archive.read("META-INF/MANIFEST.MF")
        assert archive.read(f"{asm}/ClassReader.class") == b"2.1.21"
        assert f"{asm}/SymbolTable$Entry.class" in archive.namelist()
        assert f"{asm}/tree/ClassNode.class" not in archive.namelist()
        assert f"META-INF/services/{Listener.SERVICES['junit'][1]}" in archive.namelist()
    assert stat.S_IMODE((tmp_path / "run/exchanges.jsonl").stat().st_mode) == 0o600
