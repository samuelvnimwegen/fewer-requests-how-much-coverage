"""Why a red test failed, read from the report its framework wrote."""

import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol

from lesstests.subject.java import JavaTest


@dataclass(frozen=True, slots=True)
class Failure:
    """The exception that ended a red test."""

    kind: str
    message: str

    # Each shape captures the expected value first and the found value second.
    _SHAPES: ClassVar[tuple[re.Pattern[str], ...]] = (
        # TestNG: `expected [400] but found [404]`.
        re.compile(r"expected \[(.*?)\] but found \[(.*)\]\s*$", re.S),
        # JUnit 4 and 5: `expected:<400> but was:<404>` and `expected: <400> but was: <404>`.
        re.compile(r"expected: ?<(.*?)> but was: ?<(.*)>\s*$", re.S),
        # Hamcrest and RestAssured: `Expected status code <200> but was <404>.`
        re.compile(r"Expected:?\s*(.*?)\s+but:? was:?\s*(.*?)\.?\s*$", re.S),
    )

    @property
    def check(self) -> tuple[str, str]:
        """The expected and the found value of the failed check.

        A message without such a pair gives no expected value, and the exception with its message as the found one.
        """
        for shape in self._SHAPES:
            match = shape.search(self.message)
            if match:
                return match[1], match[2]
        return "", f"{self.kind}: {self.message}".strip(": ")

    def without_name_of(self, test: JavaTest) -> "Failure":
        """Hide the name of the test itself, which TestNG puts into the message of a timeout.

        Returns:
            The failure with a fixed word in place of the test id.
        """
        # The id must stand alone, so `suite.Pet.get` leaves the longer name `suite.Pet.getPet` as it is.
        own = rf"(?<![\w.$]){re.escape(test.id)}(?![\w$])"
        return Failure(self.kind, re.sub(own, "<test>", self.message))


class Mask:
    """Hides the parts of a value that change from test to test: ids, times and values the test made up."""

    SENT = "<sent>"
    _SHAPES = (
        (re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I), "<uuid>"),
        (re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"), "<time>"),
        # Java prints an object without `toString` as its class and a hash, like `Pet@52e677af`.
        (re.compile(r"@[0-9a-f]{5,8}\b"), "@<hash>"),
        # Three digits stay, so a status code keeps its meaning.
        (re.compile(r"\d{4,}"), "<number>"),
    )

    def __init__(self, sent: Iterable[str] = ()) -> None:
        """Keep the values the test sent. A short one stays readable, since a `404` or a `true` is rarely made up."""
        made_up = {value for value in sent if len(value) >= 4 and value not in {"true", "false", "null"}}

        # The longest value goes first, so a value inside a longer one cannot split it.
        self._sent = sorted(made_up, key=lambda value: (-len(value), value))

    def apply(self, text: str) -> str:
        """Mask one value.

        Returns:
            The value with a fixed word in place of every changing part.
        """
        for shape, name in self._SHAPES:
            text = shape.sub(name, text)
        for value in self._sent:
            text = text.replace(value, self.SENT)
        return text


class FailureReport(Protocol):
    """One report format of a test framework."""

    def failure(self, folder: Path, test: JavaTest) -> Failure | None:
        """Read why a test failed from the report folder of its run.

        Returns:
            The failure, or None when the folder holds no such report or the report holds no failure of the test.
        """
        ...


class TestNgReport:
    """Reads `testng-results.xml`, which TestNG writes into its output folder."""

    __test__ = False

    def failure(self, folder: Path, test: JavaTest) -> Failure | None:
        """Read the exception of the test method, or of a setup method when the test has none.

        Returns:
            The failure, or None.
        """
        methods = [
            method
            for class_node in XmlFile.root(folder / "testng-results.xml").iter("class")
            if class_node.get("name") == test.class_name
            for method in class_node.iter("test-method")
        ]
        own = [m for m in methods if m.get("name") == test.method and m.get("is-config") != "true"]

        # A failed setup method skips the test, and then only the setup method holds the exception.
        setup = [m for m in methods if m.get("is-config") == "true"]
        for method in [*own, *setup]:
            exception = method.find("exception")
            if exception is not None:
                return Failure(exception.get("class", ""), (exception.findtext("message") or "").strip())
        return None


class JUnitXmlReport:
    """Reads `TEST-*.xml` files in the JUnit XML format, which Surefire, Gradle, pytest and TestNG write."""

    def failure(self, folder: Path, test: JavaTest) -> Failure | None:
        """Read the first failure or error of the test case.

        Returns:
            The failure, or None.
        """
        for report in sorted(folder.rglob("TEST-*.xml")):
            for case in XmlFile.root(report).iter("testcase"):
                # JUnit 5 writes the method with its brackets, like `getPet()`.
                if case.get("classname") != test.class_name or case.get("name", "").split("(")[0] != test.method:
                    continue
                for node in case:
                    if node.tag in {"failure", "error"}:
                        text = (node.text or "").strip().splitlines()
                        return Failure(node.get("type", ""), node.get("message") or (text[0] if text else ""))
        return None


class XmlFile:
    """Opens a report that may be missing or cut off, since a stopped JVM leaves half a file."""

    @staticmethod
    def root(path: Path) -> ET.Element:
        """Parse the file.

        Returns:
            Its root, or an empty element when the file is missing or broken.
        """
        try:
            return ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            return ET.Element("missing")


class FailureReports:
    """Every report format the tool reads, tried in order."""

    FORMATS: tuple[FailureReport, ...] = (TestNgReport(), JUnitXmlReport())

    @classmethod
    def failure(cls, folder: Path, test: JavaTest) -> Failure | None:
        """Read why a test failed from whatever report its run left behind.

        Returns:
            The failure of the first format that has one, or None.
        """
        found = (report.failure(folder, test) for report in cls.FORMATS)
        return next((failure for failure in found if failure is not None), None)
