from pathlib import Path

import pytest

from lesstests.subject.java import JavaSuite, JavaTest


@pytest.mark.parametrize("annotation", ["@Test", "@org.testng.annotations.Test", "@Test(enabled = (true))"])
def test_a_class_annotation_explains_how_to_make_the_tests_visible(tmp_path: Path, annotation: str) -> None:
    suite = JavaSuite(tmp_path, "api")
    suite.folder.mkdir(parents=True)
    (suite.folder / "Api.java").write_text(
        f"package api; {annotation} @java.lang.Deprecated public final class Api {{ public void get() {{}} }}"
    )
    with pytest.raises(ValueError, match="on the class.*each test method"):
        suite.tests()


def test_qualified_tests_and_other_annotations_in_two_packages(tmp_path: Path) -> None:
    suite = JavaSuite(tmp_path, "api")
    for package in ["cats", "dogs"]:
        folder = suite.folder / package
        folder.mkdir(parents=True)
        (folder / "Api.java").write_text(
            f"""package api.{package};
            import org.testng.annotations.Test;
            public class Api {{
                @org.testng.annotations.Test public void a() {{}}
                @Test(groups={{"cats","dogs"}}) @java.lang.Deprecated public void b() {{}}
                @Test(enabled = (false)) public void off() {{}}
                @Test(enabled = (true)) public void c() {{}}
                @Test public static void d() {{}}
                @Test void pack() {{}}
                @Test private void own() {{}}
                @Test protected void prot() {{}}
                @Test public synchronized void sync() {{}}
                @Test public <T> void type() {{}}
                @Test(enabled = false || true) public void expr() {{}}
            }}"""
        )
    methods = ["a", "b", "c", "d", "expr", "own", "pack", "prot", "sync", "type"]
    expected = [JavaTest(f"api.{package}.Api", method) for package in ("cats", "dogs") for method in methods]
    assert suite.tests() == expected
    assert sorted(suite.sources()) == expected


def test_qualified_private_method_keeps_nested_class_and_dollar_names(tmp_path: Path) -> None:
    suite = JavaSuite(tmp_path, "api")
    suite.folder.mkdir(parents=True)
    (suite.folder / "Api.java").write_text(
        """package api;
        public class Api {
            public static class Inner$ {
                @org.testng.annotations.Test private synchronized void get$one() {}
            }
        }"""
    )
    test = JavaTest("api.Api$Inner$", "get$one")
    assert suite.tests() == [test]
    assert suite.sources()[test] == "@org.testng.annotations.Test private synchronized void get$one() {}"
