from pathlib import Path

import pytest

from lesstests.coverage.failures import Failure, FailureReports, JUnitXmlReport, Mask, TestNgReport
from lesstests.subject.java import JavaTest

TEST = JavaTest("suite.Pet", "getPet")


def _testng(folder: Path, methods: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    report = f'<testng-results><suite><test><class name="suite.Pet">{methods}</class></test></suite></testng-results>'
    (folder / "testng-results.xml").write_text(report, encoding="utf-8")
    return folder


def _method(name: str, message: str | None, config: bool = False) -> str:
    flag = ' is-config="true"' if config else ""
    if message is None:
        return f'<test-method name="{name}" status="PASS"{flag}/>'
    exception = f'<exception class="java.lang.AssertionError"><message><![CDATA[{message}]]></message></exception>'
    return f'<test-method name="{name}" status="FAIL"{flag}>{exception}</test-method>'


@pytest.mark.parametrize(
    ("message", "check"),
    [
        ("expected [400] but found [404]", ("400", "404")),
        ("Wrong status for order 12 expected [400] but found [404]", ("400", "404")),
        ('expected [[]] but found [{"sold":1}]', ("[]", '{"sold":1}')),
        ("expected: <400> but was: <404>", ("400", "404")),
        ("status ==> expected:<true> but was:<false>", ("true", "false")),
        ("1 expectation failed.\nExpected status code <200> but was <404>.\n", ("status code <200>", "<404>")),
        ('\nExpected: is "dog"\n     but: was "cat"', ('is "dog"', '"cat"')),
    ],
)
def test_a_failure_splits_the_message_of_each_framework_into_expected_and_found(
    message: str, check: tuple[str, str]
) -> None:
    """Requirement: The words a test author adds in front of the values are not part of the check."""
    assert Failure("java.lang.AssertionError", message).check == check


def test_a_failure_without_a_pair_keeps_its_exception_as_the_found_value() -> None:
    assert Failure("java.net.ConnectException", "Connection refused").check == (
        "",
        "java.net.ConnectException: Connection refused",
    )
    assert Failure("java.lang.NullPointerException", "").check == ("", "java.lang.NullPointerException")


def test_a_failure_hides_the_name_of_its_own_test() -> None:
    """Requirement: A timeout message carries the test id, and only that id is replaced."""
    timeout = Failure("org.testng.internal.thread.ThreadTimeoutException", "Method suite.Pet.getPet() timed out")
    assert timeout.without_name_of(TEST).message == "Method <test>() timed out"
    assert timeout.without_name_of(JavaTest("suite.Pet", "get")) == timeout
    assert timeout.without_name_of(JavaTest("Pet", "getPet")) == timeout


def test_the_mask_hides_ids_times_and_sent_values_but_keeps_a_status_code() -> None:
    """Requirement: Two tests that differ only in an id or a made up value give the same text."""
    mask = Mask(["rex-the-dog", "rex", "true", "404"])
    assert mask.apply("404 for pet 1234567 named rex-the-dog") == "404 for pet <number> named <sent>"
    assert mask.apply("rex is true at 2026-11-17T15:34:33Z") == "rex is true at <time>"
    assert mask.apply("Pet@52e677af and 123e4567-e89b-12d3-a456-426614174000") == "Pet@<hash> and <uuid>"
    assert Mask().apply("expected 400") == "expected 400"


def test_the_testng_report_gives_the_exception_of_the_test_method(tmp_path: Path) -> None:
    methods = _method("other", "expected [1] but found [2]") + _method("getPet", "expected [400] but found [404]")
    folder = _testng(tmp_path, methods)
    assert TestNgReport().failure(folder, TEST) == Failure("java.lang.AssertionError", "expected [400] but found [404]")
    assert TestNgReport().failure(folder, JavaTest("suite.Other", "getPet")) is None


def test_the_testng_report_falls_back_to_a_failed_setup_method(tmp_path: Path) -> None:
    """Requirement: A test skipped by a failed setup still has a reason."""
    skipped = '<test-method name="getPet" status="SKIP"/>'
    folder = _testng(tmp_path, _method("setUp", "no service", config=True) + skipped)
    assert TestNgReport().failure(folder, TEST) == Failure("java.lang.AssertionError", "no service")


def test_a_passed_missing_or_broken_report_gives_no_failure(tmp_path: Path) -> None:
    assert TestNgReport().failure(_testng(tmp_path / "passed", _method("getPet", None)), TEST) is None
    assert TestNgReport().failure(tmp_path / "missing", TEST) is None
    (tmp_path / "testng-results.xml").write_text("<testng-results><suite>", encoding="utf-8")
    assert TestNgReport().failure(tmp_path, TEST) is None


def test_the_junit_xml_report_reads_failures_and_errors(tmp_path: Path) -> None:
    """Requirement: A JUnit 5 name with brackets is the same method, and an error counts like a failure."""
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "TEST-suite.Pet.xml").write_text(
        '<testsuite><testcase classname="suite.Pet" name="getPet()">'
        '<failure message="expected: &lt;400&gt; but was: &lt;404&gt;" type="org.opentest4j.AssertionFailedError">'
        "trace</failure></testcase>"
        '<testcase classname="suite.Pet" name="addPet"><error type="java.lang.IllegalStateException">'
        "java.lang.IllegalStateException: boom\n at suite.Pet.addPet</error></testcase>"
        '<testcase classname="suite.Pet" name="green"/></testsuite>',
        encoding="utf-8",
    )
    report = JUnitXmlReport()
    assert report.failure(tmp_path, TEST) == Failure(
        "org.opentest4j.AssertionFailedError", "expected: <400> but was: <404>"
    )
    assert report.failure(tmp_path, JavaTest("suite.Pet", "addPet")) == Failure(
        "java.lang.IllegalStateException", "java.lang.IllegalStateException: boom"
    )
    assert report.failure(tmp_path, JavaTest("suite.Pet", "green")) is None


def test_the_first_format_with_a_failure_wins(tmp_path: Path) -> None:
    folder = _testng(tmp_path, _method("getPet", "from TestNG"))
    (folder / "TEST-suite.Pet.xml").write_text(
        '<testsuite><testcase classname="suite.Pet" name="getPet"><failure message="from JUnit"/></testcase>'
        '<testcase classname="suite.Pet" name="onlyHere"><failure message="from JUnit"/></testcase></testsuite>',
        encoding="utf-8",
    )
    assert FailureReports.failure(folder, TEST) == Failure("java.lang.AssertionError", "from TestNG")
    assert FailureReports.failure(folder, JavaTest("suite.Pet", "onlyHere")) == Failure("", "from JUnit")
    assert FailureReports.failure(tmp_path / "empty", TEST) is None
