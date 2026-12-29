import json
from pathlib import Path

import pytest
from conftest import NoteApi, SuiteFolder

from lesstests.cli import main

# The pick takes the second test in place of the first, but it needs the note of the first.
SUITE = """
def test_add(): assert call("POST", body="a") == ["a"]
def test_add_second():
    assert call("POST", body="b") == ["a", "b"]
    assert call("GET") == ["a", "b"]
def test_list(): assert call("GET") == ["a", "b"]
def test_red(): assert call("DELETE", "/other") == ["red"]
def test_local(): assert 1 + 1 == 2
def test_timeout():
    with pytest.raises(OSError): call("GET", "/slow", timeout=0.05)
"""


class CommandLine:
    """Calls the command line and reads the lists it writes."""

    def __init__(self, suite: SuiteFolder, capsys: pytest.CaptureFixture[str]) -> None:
        self.suite, self.capsys, self.out = suite, capsys, suite.folder / "run"
        self.recording = ["--recording", str(self.out)]

    def run(self, *arguments: str) -> tuple[object, str]:
        with pytest.raises(SystemExit) as stop:
            main(arguments)
        printed = self.capsys.readouterr()
        return stop.value.code, f"{printed.out}{printed.err}{stop.value.code}"

    def auto(self, code: str, *options: str) -> tuple[object, str]:
        self.suite.write(code)
        command, upstream = self.suite.settings.command, self.suite.settings.upstream
        return self.run("auto", *options, "--upstream", upstream, "--out", str(self.out), "--", *command)

    def names(self, file: str) -> list[str]:
        return [line.partition("::test_")[2] for line in (self.out / file).read_text().splitlines()]


@pytest.fixture
def lesstests(suite: SuiteFolder, capsys: pytest.CaptureFixture[str]) -> CommandLine:
    return CommandLine(suite, capsys)


def test_auto_gives_a_small_suite_that_passes_alone(lesstests: CommandLine, api: NoteApi, tmp_path: Path) -> None:
    code, printed = lesstests.auto(SUITE, "--reset", lesstests.suite.clear(api.url), "--reset-when", "once")
    assert code == 0, printed
    assert "GET /slow: no full answer" in printed and "1 tests sent no request" in printed
    assert lesstests.names("kept.txt") == ["add_second", "timeout"]
    assert lesstests.names("repaired.txt") == ["add", "add_second", "timeout"]
    report = json.loads((lesstests.out / "reduction.json").read_text())
    assert report["items"]["kept"] == report["items"]["full"] and list(report["not_passed"].values()) == ["failed"]

    # A keep file and a share.
    keep = tmp_path / "keep.txt"
    keep.write_text((lesstests.out / "repaired.txt").read_text().splitlines()[0] + "\n\n")
    assert lesstests.run("reduce", *lesstests.recording, "--keep", str(keep), "--share", "0.6")[0] == 0
    assert lesstests.names("kept.txt") == ["add", "list", "timeout"]

    # Mistakes give one line.
    command, record = lesstests.suite.settings.command, ["record", "--out", str(tmp_path), "--upstream"]
    (lesstests.out / "kept.txt").write_text("typo\n")
    keep.write_text("typo\n")
    for arguments, message in [
        (["reduce", *lesstests.recording, "--share", "50"], "--share is a part"),
        (["reduce", *lesstests.recording, "--share", "0"], "--share is a part"),
        (["reduce", *lesstests.recording, "--keep", str(keep)], "typo did not pass in this recording"),
        (["repair", *lesstests.recording], "typo did not pass in this recording"),
        (["reduce", "--recording", str(tmp_path)], "No such file"),
        ([*record, "ftp://a", "--", "b"], "The upstream must be"),
        ([*record, "127.0.0.1:80a", "--", "b"], "Port could not be cast"),
        ([*record, api.url, "--reset", "echo no database; exit 1", "--", *command], "command failed: no database"),
    ]:
        assert message in lesstests.run(*arguments)[1]


def test_auto_stops_without_any_answer(lesstests: CommandLine, api: NoteApi) -> None:
    api.raw["/cut"] = ""
    for code, message in [
        ("def test_a(): pass", "Point the tests at LESSTESTS_PROXY"),
        ("def test_a(): call('GET', '/cut')", "such as GET /cut: RemoteDisconnected"),
    ]:
        status, printed = lesstests.auto(code)
        assert status == 1 and message in printed
    assert "nothing to pick from" in lesstests.run("reduce", *lesstests.recording)[1]


def test_a_new_pick_drops_the_old_list_and_misleading_runs_give_a_warning(lesstests: CommandLine, api: NoteApi) -> None:
    link = json.dumps({"notes": f"{api.url}/notes"}).replace("/", "\\/")
    api.raw["/link"] = f"HTTP/1.1 200 OK\nContent-Length: {len(link)}\n\n{link}"
    code, printed = lesstests.auto("def test_link(): assert call('GET', '/link')")
    assert code == 0 and "::test_link. Requests that follow it skip the proxy" in printed
    assert "There is no --reset command" in printed and lesstests.names("repaired.txt") == ["link"]

    assert lesstests.run("reduce", *lesstests.recording)[0] == 0
    assert not (lesstests.out / "repaired.txt").exists()
