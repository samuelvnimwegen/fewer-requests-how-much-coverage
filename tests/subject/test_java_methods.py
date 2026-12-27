from pathlib import Path

from lesstests.merge.merger import JavaTestFile, MapPair
from lesstests.subject.java import JavaSuite, JavaTest


def _source(tmp_path: Path, text: str) -> tuple[JavaSuite, JavaTestFile]:
    suite = JavaSuite(tmp_path, "sample")
    suite.folder.mkdir(parents=True)
    file = suite.folder / "Api.java"
    file.write_text("package sample;\n" + text)
    return suite, JavaTestFile(file)


def test_same_method_in_two_classes_has_two_owners(tmp_path: Path) -> None:
    suite, file = _source(
        tmp_path,
        """
        public class Api {
            public static class Nested {
                @Test public void fetch() { get("/inner", null, null); }
            }
            @Test public void fetch() { get("/outer", null, null); }
        }
        """,
    )
    outer = JavaTest("sample.Api", "fetch")
    inner = JavaTest("sample.Api$Nested", "fetch")
    assert suite.tests() == [outer, inner]
    assert '"/inner"' in suite.sources()[inner]
    assert '"/outer"' in suite.sources()[outer]
    method = file.method("fetch")
    assert method is not None
    copied = method.copy(file.source.text, "added", [MapPair('"name"', '"pet"')], [])
    assert '"/outer"' in copied and '"/inner"' not in copied


def test_escaped_quotes_in_text_block_hide_fake_test_and_braces(tmp_path: Path) -> None:
    suite, file = _source(
        tmp_path,
        r'''
        public class Api {
            @Test public void fetch() {
                String doc = """
                    \""" @Test public void fake() {} } {
                    """;
                get("/outer", null, null);
                check();
            }
        }
        ''',
    )
    assert suite.tests() == [JavaTest("sample.Api", "fetch")]
    assert "check();" in next(iter(suite.sources().values()))
    assert file.method("fetch") is not None


def test_method_body_starts_after_annotated_parameters(tmp_path: Path) -> None:
    suite, file = _source(
        tmp_path,
        """
        public class Api {
            @Test(groups = {"a", "b"}) public void fetch(@Tags({"x", "y"}) String name) {
                get("/outer", null, null);
                check();
            }
        }
        """,
    )
    assert "check();" in next(iter(suite.sources().values()))
    assert file.method("fetch") is not None


def test_unrequested_nested_test_does_not_count_as_traffic_of_its_parent(tmp_path: Path) -> None:
    import pytest

    from lesstests.subject.java import Outcome, TestNgLauncher

    (tmp_path / "testng-results.xml").write_text("""<testng-results>
        <class name="sample.Api"><test-method name="fetch" status="PASS"/></class>
        <class name="sample.Api$Nested"><test-method name="extra" status="PASS"/></class>
    </testng-results>""")
    outer = JavaTest("sample.Api", "fetch")
    inner = JavaTest("sample.Api$Nested", "extra")
    launcher = TestNgLauncher()
    with pytest.raises(ValueError, match=r"sample.Api\$Nested.extra"):
        launcher.outcomes(tmp_path, [outer])
    assert launcher.outcomes(tmp_path, [outer, inner]) == {outer: Outcome.PASSED, inner: Outcome.PASSED}


def test_dollar_sign_is_part_of_a_java_identifier(tmp_path: Path) -> None:
    suite, _ = _source(
        tmp_path,
        """
        public class Api {
            public static class Nested { @Test public void fetch() {} }
            public static class Nested$ {
                @Test public void fetch() {}
                @Test public void fetch$more() {}
            }
        }
        """,
    )
    assert suite.tests() == [
        JavaTest("sample.Api$Nested", "fetch"),
        JavaTest("sample.Api$Nested$", "fetch"),
        JavaTest("sample.Api$Nested$", "fetch$more"),
    ]
