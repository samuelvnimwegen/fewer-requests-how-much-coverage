import re
import socket
import sys
from pathlib import Path

import pytest
from conftest import NoteApi, SuiteFolder

from lesstests.running.journal import ResetPolicy
from lesstests.traffic.recording import SuiteRecording

# Does what pytest-rerunfailures does: it calls the first red report a "rerun" and runs the test again.
RETRY_PLUGIN = """
from _pytest.runner import runtestprotocol

def pytest_runtest_protocol(item, nextitem):
    for attempt in range(2) if "retry" in item.name else ():
        reports = runtestprotocol(item, nextitem=nextitem, log=False)
        again = attempt == 0 and any(report.failed for report in reports)
        for report in reports:
            report.outcome = "rerun" if again and report.failed else report.outcome
            item.ihook.pytest_runtest_logreport(report=report)
        if not again:
            return True
        item._initrequest()
"""

# Every name says which outcome the test should get.
EVERY_KIND_OF_TEST = """
@pytest.fixture(scope="module", autouse=True)
def module_note(): call("POST", "/module"); yield; call("DELETE", "/module")
@pytest.fixture
def broken_setup(): raise RuntimeError(call("GET", "/setup"))
@pytest.fixture
def broken_teardown(): yield; raise RuntimeError
def test_passed(): call("GET", "/1")
def test_failed(): assert call("GET", "/2") == "red"
def test_failed_setup(broken_setup): pass
def test_failed_teardown(broken_teardown): call("GET", "/3")
@pytest.mark.xfail
def test_passed_as_it_may_fail(): assert call("GET", "/4") == "red"
@pytest.mark.xfail(strict=True)
def test_failed_as_it_must_fail(): call("GET", "/5")
@pytest.mark.skip
def test_skipped(): pass
def test_skipped_halfway(): call("GET", "/6"); pytest.skip()
def test_passed_but_a_part_skips(subtests):
    with subtests.test("part"): pytest.skip()
    call("GET", "/7")
def test_failed_in_a_part(subtests):
    with subtests.test("part"): assert False
attempts = []
def test_passed_on_retry(): attempts.append(1); call("GET", "/8"); assert len(attempts) == 2
def test_failed_on_retry(): call("GET", "/9"); assert False
@pytest.mark.parametrize("text", ["a\\nb", "é\\u2028"])
def test_passed_é(text): pass
class TestClass:
    @pytest.fixture(scope="class", autouse=True)
    @staticmethod
    def class_note(): call("GET", "/class")
    def test_passed_1(self): pass
    def test_passed_2(self): pass
"""


def test_every_kind_of_test_gets_its_outcome_and_its_own_requests(suite: SuiteFolder, tmp_path: Path) -> None:
    (tmp_path / "conftest.py").write_text(RETRY_PLUGIN)
    suite.write(EVERY_KIND_OF_TEST)
    recording = suite.run("-x", "--tb=no")

    assert [test.name for test in recording.tests if f"test_{test.outcome}" not in test.name] == []
    sent = [" ".join(exchange.request.target for exchange in test.exchanges) for test in recording.tests]
    expected = "/module /1, /2, /setup, /3, /4, /5, , /6, /7, , /8 /8, /9 /9, , , /class, /module"
    assert ", ".join(sent) == expected

    # A second run of some of them runs exactly those, also through the saved recording.
    recording.save(tmp_path / "run")
    loaded = SuiteRecording.load(tmp_path / "run")
    assert [test.to_dict() for test in loaded.tests] == [test.to_dict() for test in recording.tests]
    some = [test.name for test in loaded.tests if "é" in test.name or "passed_2" in test.name]
    assert [test.name for test in suite.run(only=some).tests] == some
    assert loaded.red([*some, "gone"]) == ["gone"]


@pytest.mark.parametrize(
    ("code", "arguments", "message"),
    [
        ("def test_a(): os._exit(0)", [], r"stopped during .*::test_a with exit code 0"),
        ("def test_a(): import atexit, signal; atexit.register(os.kill, os.getpid(), 9)", [], "Signal 9 stopped"),
        ("def test_a(): pass", ["-n", "2"], "Add -n 0 to the pytest command"),
        ("def test_a(): pass", ["-p", "no:lesstests_pytest"], "gave exit code 0. .* load the hook"),
        ("import nothing_like_this", [], "gave exit code 2"),
    ],
)
def test_a_run_that_cannot_be_trusted_is_refused(
    suite: SuiteFolder, capfd: pytest.CaptureFixture[str], code: str, arguments: list[str], message: str
) -> None:
    suite.write(code)
    with pytest.raises(RuntimeError) as refusal:
        suite.run(*arguments)
    assert re.search(message, f"{capfd.readouterr().err}{refusal.value}")


# A small test runner that speaks the control protocol without the pytest hook. Each argument is one call.
OTHER_RUNNER = """
import http.client, os, sys
for event, _, name in (call.partition(" ") for call in sys.argv[1:]):
    connection = http.client.HTTPConnection(os.environ["LESSTESTS_CONTROL"].removeprefix("http://"))
    connection.request("POST", f"/{event}", name.encode())
    print(connection.getresponse().read())
"""


@pytest.mark.parametrize(
    ("calls", "message"),
    [
        (["start a", "start b", "passed b"], "b started while a still ran"),
        (["start a", "passed b"], "b ended but it was not running"),
        (["start a\nb"], "not one line of text"),
        (["start a\n"], "not one line of text"),
        (["start other", "passed other"], "1 tests that were not asked for, such as other"),
    ],
)
def test_a_runner_that_breaks_the_protocol_is_refused(suite: SuiteFolder, calls: list[str], message: str) -> None:
    suite.settings.command = [sys.executable, "-c", OTHER_RUNNER, *calls]
    with pytest.raises(RuntimeError, match=message):
        suite.run(only=["a"])


def test_a_test_that_runs_again_keeps_its_worst_outcome(suite: SuiteFolder) -> None:
    calls = ["start a", "failed a", "start a", "passed a", "start b", "skipped b"]
    suite.settings.command = [sys.executable, "-c", OTHER_RUNNER, *calls]
    assert [(test.name, test.outcome.value) for test in suite.run().tests] == [("a", "failed"), ("b", "skipped")]


@pytest.mark.parametrize(
    ("policy", "resets", "last"),
    [(ResetPolicy.EVERY_TEST, 5, []), (ResetPolicy.AFTER_WRITES, 3, []), (ResetPolicy.ONCE, 1, [1, 1])],
)
def test_a_reset_policy(suite: SuiteFolder, api: NoteApi, policy: ResetPolicy, resets: int, last: list[int]) -> None:
    api.notes = ["from before"]
    with socket.create_server(("127.0.0.1", 0)) as free:
        suite.settings.port = free.getsockname()[1]
    calls = '@pytest.mark.parametrize("method", ["POST", "GET", "GET", "POST", "GET"])'
    suite.write(f'{calls}\ndef test_call(method): call(method, body=1 if method == "POST" else None)')

    # The reset goes through the proxy and leaves a process behind, as a script that restarts a server does.
    suite.settings.reset = f"sleep 3 & {suite.clear(f'http://127.0.0.1:{suite.settings.port}')}"
    suite.settings.reset_when = policy

    recording = suite.run()
    assert (recording.resets, recording.outside) == (resets, resets)
    assert recording.tests[-1].exchanges[0].response.json == {"notes": last}
    assert recording.seconds < 3
