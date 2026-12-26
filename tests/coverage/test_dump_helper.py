import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from lesstests.coverage.jacoco import CodeCounter, JaCoCo, _CoverageHelper
from tests.coverage.test_jacoco import APP, _compile_and_run


@pytest.fixture
def helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _CoverageHelper:
    jdk = tmp_path / "jdk"
    (jdk / "bin").mkdir(parents=True)
    (jdk / "release").write_text("JDK 21")
    for launcher in ("java", "javac"):
        path = jdk / "bin" / launcher
        path.write_text(launcher)
        path.chmod(0o755)
    monkeypatch.setenv("PATH", str(jdk / "bin"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    source = tmp_path / "Counter.java"
    source.write_text("source")
    cli = tmp_path / "jacococli.jar"
    cli.write_bytes(b"cli")
    return _CoverageHelper(source, cli)


@pytest.fixture
def compiles(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []

    def compile_helper(command: list[str], cwd: Path, **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert Path(command[0]).name == "javac"
        calls.append(cwd)
        (cwd / "Counter.class").write_bytes((cwd / "Counter.java").read_bytes())
        (cwd / "Counter$Job.class").write_bytes((cwd / "jacococli.jar").read_bytes())
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", compile_helper)
    return calls


def test_reuse_across_counts_only_with_the_same_inputs(helper: _CoverageHelper, compiles: list[Path]) -> None:
    first = helper.command()
    assert first == _CoverageHelper(helper.source, helper.cli).command()
    assert len(compiles) == 1
    assert first[-1] == "Counter"
    jar, cli = first[2].split(os.pathsep)
    assert cli == str(helper.cli)
    with zipfile.ZipFile(jar) as archive:
        assert archive.read("Counter.class") == b"source"
        assert archive.read("Counter$Job.class") == b"cli"

    commands = [first]
    for path in (
        helper.source,
        helper.cli,
        helper.source.parent / "jdk" / "release",
        Path(first[0]).with_name("javac"),
    ):
        path.write_text("changed")
        command = helper.command()
        assert command not in commands
        commands.append(command)
    assert len(compiles) == 5
    assert all(not folder.exists() for folder in compiles)


def test_partial_jar_is_rebuilt(helper: _CoverageHelper, compiles: list[Path]) -> None:
    command = helper.command()
    jar = Path(command[2].split(os.pathsep)[0])
    jar.write_bytes(jar.read_bytes()[:100])
    assert helper.command() == command
    assert len(compiles) == 2
    with zipfile.ZipFile(jar) as archive:
        assert archive.testzip() is None


def test_failed_compile_publishes_nothing_and_can_retry(
    helper: _CoverageHelper, compiles: list[Path], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fail(command: list[str], cwd: Path, **kwargs: object) -> subprocess.CompletedProcess[str]:
        (cwd / "Counter.class").write_bytes(b"partial")
        return subprocess.CompletedProcess(command, 1, "", "compiler failed")

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "run", fail)
        with pytest.raises(RuntimeError, match="compiler failed"):
            helper.command()
    assert not list((tmp_path / "cache").rglob("*.jar"))
    assert helper.command()[-1] == "Counter"
    assert len(compiles) == 1


def test_unavailable_cache_keeps_source_launch(helper: _CoverageHelper, tmp_path: Path) -> None:
    (tmp_path / "cache").touch()
    assert helper.command() == ["java", "-cp", str(helper.cli), str(helper.source)]


@pytest.mark.skipif(not os.environ.get("LESSTESTS_JACOCO"), reason="needs LESSTESTS_JACOCO and a JDK")
def test_join_leaves_shared_dumps_and_idle_mask_unchanged(tmp_path: Path) -> None:
    jacoco = JaCoCo.at(Path(os.environ["LESSTESTS_JACOCO"]))
    classes, pos = _compile_and_run(tmp_path, jacoco, APP, "a", "pos")
    _, neg = _compile_and_run(tmp_path, jacoco, APP, "b", "neg")
    counter = CodeCounter(jacoco, [classes], "demo/", pos)
    both, positive, negative = frozenset([pos, neg]), frozenset([pos]), frozenset([neg])
    groups = {both: True, positive: True, negative: True}
    for masked in (True, False):
        batch = counter.count(groups, masked=masked)
        for group in groups:
            assert batch[group] == counter.count({group: True}, masked=masked)[group]
        assert batch[negative].covered.branches > 0
        if masked:
            assert batch[positive].covered.branches == 0
            assert batch[both] == batch[negative]
        else:
            assert batch[both].covered.branches > batch[positive].covered.branches

    # A resumed recording can replace a dump at the same path.
    neg.write_bytes(pos.read_bytes())
    assert counter.count({negative: False})[negative].covered.branches == 0


@pytest.mark.skipif(not os.environ.get("LESSTESTS_JACOCO"), reason="needs LESSTESTS_JACOCO and a JDK")
def test_single_use_dumps_fit_when_only_their_union_fits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jacoco = JaCoCo.at(Path(os.environ["LESSTESTS_JACOCO"]))
    source = tmp_path / "WriteDump.java"
    source.write_text(
        """import java.nio.file.*;
import org.jacoco.cli.internal.core.data.*;

class WriteDump {
    public static void main(String[] args) throws Exception {
        try (var stream = Files.newOutputStream(Path.of(args[0]))) {
            var writer = new ExecutionDataWriter(stream);
            for (int i = 0; i < 256; i++) {
                var data = new ExecutionData(i, "demo/Type" + i, 2048);
                data.getProbes()[i] = true;
                writer.visitClassExecution(data);
            }
        }
    }
}
"""
    )
    dump = tmp_path / "data.exec"
    subprocess.run(["java", "-cp", str(jacoco.cli), str(source), str(dump)], check=True)
    # The 192 paths would hold 96 MiB of boolean arrays if the helper kept all their probes.
    paths = frozenset(tmp_path / f"{index}.exec" for index in range(192))
    for path in paths:
        path.hardlink_to(dump)
    monkeypatch.setenv("JDK_JAVA_OPTIONS", "-Xmx64m")
    group = CodeCounter(jacoco, [], "demo/", None).count({paths: False})[paths]
    assert group.missing == {f"demo/Type{index}" for index in range(256)}
