import json
import subprocess
from pathlib import Path
from typing import TextIO

import pytest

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
