import shutil
from pathlib import Path

import pytest

from lesstests.subject.assertions import AssertionAgent, AssertionTrace

SITE = "suite.Pet#addPet:26"
PASSED = (
    "begin\tsuite.Pet.addPet",
    f"assert\t{SITE}\torg.testng.Assert.assertEquals\tpass",
    "end\tsuite.Pet.addPet\tok",
)
FAILED = (
    "begin\tsuite.Pet.addPet",
    "assert\tsuite.Pet#addPet:20\torg.testng.Assert.assertNotNull\tpass",
    f"assert\t{SITE}\torg.testng.Assert.assertEquals\tfail\tjava.lang.AssertionError",
    f"end\tsuite.Pet.addPet\tthrow\tjava.lang.AssertionError\t{SITE}\tassertion",
    "begin\tsuite.Pet.cleanUp",
    "assert\tsuite.Pet#cleanUp:40\torg.testng.Assert.assertTrue\tpass",
    "end\tsuite.Pet.cleanUp\tok",
)


def test_a_passing_run_keeps_every_check_and_no_end() -> None:
    trace = AssertionTrace(PASSED)
    assert trace.observed
    assert trace.checks == (f"{SITE}\torg.testng.Assert.assertEquals\tpass",)
    assert trace.terminal is None


def test_a_failing_run_stops_at_the_failed_assertion() -> None:
    trace = AssertionTrace(FAILED)
    assert trace.checks == (
        "suite.Pet#addPet:20\torg.testng.Assert.assertNotNull\tpass",
        f"{SITE}\torg.testng.Assert.assertEquals\tfail",
    )
    assert trace.terminal == f"assertion\t{SITE}\torg.testng.Assert.assertEquals"


def test_an_error_outside_an_assertion_names_its_exception_and_site() -> None:
    trace = AssertionTrace(
        (
            "begin\tsuite.Pet.addPet",
            "assert\tsuite.Pet#addPet:20\torg.testng.Assert.assertNotNull\tpass",
            "end\tsuite.Pet.addPet\tthrow\tjava.lang.NullPointerException\tsuite.Pet#addPet:22\tother",
        )
    )
    assert trace.terminal == "other\tjava.lang.NullPointerException\tsuite.Pet#addPet:22"
    assert trace.checks == ("suite.Pet#addPet:20\torg.testng.Assert.assertNotNull\tpass",)


def test_same_checks_ignores_failure_messages_but_not_sites() -> None:
    assert AssertionTrace(FAILED).same_checks(AssertionTrace(FAILED))
    moved = tuple(line.replace(":26", ":27") for line in FAILED)
    assert not AssertionTrace(FAILED).same_checks(AssertionTrace(moved))
    assert not AssertionTrace(PASSED).same_checks(AssertionTrace(FAILED))


def test_a_missing_file_is_an_unobserved_trace(tmp_path: Path) -> None:
    trace = AssertionTrace.read(tmp_path / "none.tsv")
    assert not trace.observed
    assert trace.terminal is None


def test_the_newest_byte_buddy_wins(tmp_path: Path) -> None:
    for version in ("1.9.0", "1.18.11", "1.18.2"):
        folder = tmp_path / version
        folder.mkdir()
        (folder / f"byte-buddy-{version}.jar").write_bytes(b"")
    (tmp_path / "1.18.11" / "byte-buddy-1.18.11-sources.jar").write_bytes(b"")
    assert AssertionAgent.byte_buddy([tmp_path]).name == "byte-buddy-1.18.11.jar"
    with pytest.raises(FileNotFoundError):
        AssertionAgent.byte_buddy([tmp_path / "empty"])


def test_the_agent_goes_into_every_test_jvm(tmp_path: Path) -> None:
    settings = AssertionAgent(tmp_path / "agent.jar").settings(tmp_path / "trace.tsv")
    options = settings.public_env["JAVA_TOOL_OPTIONS"]
    assert f"-javaagent:{tmp_path / 'agent.jar'}" in options
    assert f"-Dlesstests.assertions={tmp_path / 'trace.tsv'}" in options
    assert "packages" not in options
    limited = AssertionAgent(tmp_path / "agent.jar").settings(tmp_path / "trace.tsv", ("generations.", "client."))
    assert "-Dlesstests.assertions.packages=generations.,client." in limited.public_env["JAVA_TOOL_OPTIONS"]


@pytest.mark.skipif(shutil.which("javac") is None, reason="needs a JDK")
def test_the_agent_builds_against_the_cached_byte_buddy(tmp_path: Path) -> None:
    try:
        library = AssertionAgent.byte_buddy()
    except FileNotFoundError:
        pytest.skip("no Byte Buddy in the caches")
    agent = AssertionAgent.build(tmp_path, library)
    assert agent.jar.is_file()
    assert "Premain-Class: lesstests.AssertionTrace" in (tmp_path / "MANIFEST.MF").read_text()
