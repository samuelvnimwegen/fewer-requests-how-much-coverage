import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from lesstests import cli
from lesstests.suite import pick
from lesstests.suite.layout import Call, SuiteRecording

pytest.importorskip("resource", reason="Needs a limit on the file size")

FULL = """
import resource, sys
from lesstests.cli import main
resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[1]),) * 2)
main(sys.argv[2:])
"""


@pytest.mark.parametrize("lines", [0, 1, 2])
def test_a_full_disk_leaves_no_short_list_next_to_an_earlier_order(tmp_path: Path, lines: int) -> None:
    """Requirement: A list that lost tests must not pass repair because an earlier run left a good order."""
    tests = ["first", "second", "third"]
    calls = [Call(test, "GET", f"/{test}", 200) for test in tests]
    source, out = tmp_path / "suite.jsonl", tmp_path / "pick"
    SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
    command = ["reduce", "--recording", str(source), "--out", str(out), "--budgets", "100", "cover"]
    cli.main(command)
    assert (out / "cover.txt").read_text().split() == tests

    room = len("".join(f"{test}\n" for test in tests[:lines]))
    stopped = subprocess.run([sys.executable, "-c", FULL, str(room), *command], capture_output=True, text=True)
    assert stopped.returncode == 2 and "File too large" in stopped.stderr
    assert not list(out.iterdir())
    cli.main(command)
    assert (out / "cover.txt").read_text() == (out / "order.txt").read_text() == "first\nsecond\nthird\n"


def _stop_at(monkeypatch: pytest.MonkeyPatch, step: int) -> None:
    """Stop the command just before one of its writes or moves, as a kill would."""
    left = iter(range(step))

    def stopped(action: Callable[..., Any]) -> Callable[..., Any]:
        def run(*args: Any) -> Any:
            if next(left, None) is None:
                raise KeyboardInterrupt
            return action(*args)

        return run

    monkeypatch.setattr(pick, "write_private", stopped(pick.write_private))
    monkeypatch.setattr(Path, "replace", stopped(Path.replace))


@pytest.mark.parametrize("earlier", [False, True])
def test_a_stopped_reduce_leaves_no_list_that_the_next_one_forgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, earlier: bool
) -> None:
    """Requirement: A list of another recording must not stay next to a new order with the same tests."""
    tests = ["first", "second", "third"]
    commands = []
    for name, paths, budgets in (
        ("old", ("pets", "pets", "owners"), ["50", "cover"]),
        ("new", ("pets", "owners", "vets"), ["cover"]),
    ):
        source = tmp_path / f"{name}.jsonl"
        calls = [Call(test, "GET", f"/{path}", 200) for test, path in zip(tests, paths, strict=True)]
        SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
        commands.append(["reduce", "--recording", str(source), "--budgets", *budgets, "--out"])
    old, new = commands
    finished, step = False, -1
    while not finished:
        step += 1
        out = tmp_path / str(step)
        if earlier:
            cli.main([*old, str(out)])
        with monkeypatch.context() as patch:
            _stop_at(patch, step)
            try:
                cli.main([*old, str(out)])
                finished = True
            except KeyboardInterrupt:
                finished = False
        assert finished or not (out / "order.txt").exists()
        cli.main([*new, str(out)])
        assert {path.name for path in out.glob("*.txt")} == {"cover.txt", "order.txt"}
    assert step > 3


def test_a_full_disk_leaves_no_short_list_in_a_part(tmp_path: Path) -> None:
    """Requirement: Every part is a pick that repair reads, so it must be whole too."""
    command = ["reduce", "--same-api"]
    for number in range(2):
        tests = [f"part{number}_{index}_{'x' * 400}" for index in range(3)]
        calls = [Call(test, "GET", f"/{test}", 200) for test in tests]
        source = tmp_path / f"{number}.jsonl"
        SuiteRecording(tests, dict.fromkeys(tests, "passed"), calls).save(source)
        command += ["--recording", str(source)]
    command.append("--out")
    cli.main([*command, str(tmp_path / "good")])
    sizes = {path.stat().st_size for path in (tmp_path / "good").rglob("*.*")} - {0}
    for room in sorted(size - 1 for size in sizes):
        out = tmp_path / str(room)
        full = [sys.executable, "-c", FULL, str(room), *command, str(out)]
        stopped = subprocess.run(full, capture_output=True, text=True)
        assert stopped.returncode == 2 and "File too large" in stopped.stderr
        assert not list(out.rglob("order.txt"))
