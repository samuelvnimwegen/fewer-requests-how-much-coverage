from pathlib import Path

from lesstests.repair.runner import JUnitIds, JUnitReport


def test_hurl_report_names_the_complete_file_without_a_class(tmp_path: Path) -> None:
    report = tmp_path / "report.xml"
    report.write_text(
        '<testsuites><testsuite tests="2" errors="0" failures="1">'
        '<testcase id="flow files/seed.hurl" name="flow files/seed.hurl" time="0.001" />'
        '<testcase id="flow files/check#1.hurl" name="flow files/check#1.hurl" time="0.002">'
        "<failure>Assert status code</failure></testcase></testsuite></testsuites>"
    )
    ids = ["#flow files/seed.hurl", "#flow files/check#1.hurl"]
    assert JUnitReport(report).red(ids, JUnitIds()) == {ids[1]}
    assert JUnitReport(report).red([*ids, "#missing.hurl"], JUnitIds()) is None
