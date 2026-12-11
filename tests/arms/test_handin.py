from pathlib import Path

import pytest
from fake_arms import handin_folder, manifest

from lesstests.arms.handin import BlindLevel, HandedInSuite, HandInError, Manifest, Origin, SizeLimits, SuiteSize
from lesstests.arms.scoring import UnsupportedSystemError
from lesstests.arms.verdict import Verdict
from lesstests.cli import main


def test_load_reads_every_field(tmp_path: Path) -> None:
    """Requirement: A handed in folder loads into a manifest with its level, limits and fault set origins."""
    handin = HandedInSuite.load(handin_folder(tmp_path))
    found = handin.manifest
    assert handin.folder == tmp_path / "handin"
    assert found.level is BlindLevel.COULD_NOT
    assert found.limits == SizeLimits(2, 50, None, 140)
    assert found.size == SuiteSize(2, 2, 40, 0)
    assert [(ref.name, ref.origin) for ref in found.fault_sets] == [
        ("answers", Origin.MADE_HERE),
        ("benchmark", Origin.PUBLIC),
    ]


def test_manifest_names_every_problem() -> None:
    """Requirement: A wrong manifest fails with one error that lists every problem."""
    raw = manifest(level="peeked", run=True, limits={"tests": -1, "lines": 5}, fault_sets=[{"name": "x"}])
    with pytest.raises(HandInError) as error:
        Manifest.from_dict(raw)
    text = str(error.value)
    for part in (
        "level must be 'could not' or 'did not'",
        "run must be int",
        "limits.tests must not be negative",
        "fault_sets[0].origin",
        "fault_sets[0].made_by",
    ):
        assert part in text


def test_manifest_names_wrong_types_instead_of_crashing() -> None:
    """Requirement: A list or object where a choice belongs joins the other problems."""
    raw = manifest(level=[], fault_sets=[{"name": "x", "origin": {}, "made_by": "y"}])
    with pytest.raises(HandInError) as error:
        Manifest.from_dict(raw)
    assert "level must be" in str(error.value)
    assert "fault_sets[0].origin must be" in str(error.value)


def test_manifest_keeps_a_zero_line_length_and_case_limits() -> None:
    """Requirement: An explicit line length of zero stays zero, and a case limit is read."""
    found = Manifest.from_dict(manifest(limits={"tests": 8, "lines": 242, "cases": 8, "line_length": 0}))
    assert found.limits == SizeLimits(8, 242, 8, 0)


def test_manifest_rejects_twin_fault_sets() -> None:
    """Requirement: Fault set names are unique."""
    twin = {"name": "answers", "origin": "public", "made_by": "x"}
    with pytest.raises(HandInError, match="names must be unique"):
        Manifest.from_dict(manifest(fault_sets=[twin, twin]))
    with pytest.raises(HandInError, match="must be a JSON object"):
        Manifest.from_dict([])


def test_optional_fields_default() -> None:
    """Requirement: Cases, lines and long lines may be missing, and the line length defaults to 140."""
    found = Manifest.from_dict(manifest(size={"tests": 3}))
    assert found.size == SuiteSize(3, None, None, None, None)
    assert Manifest.from_dict(manifest(size={"tests": 3, "longest_line": 120})).size.longest_line == 120
    assert found.limits.line_length == 140


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        (lambda folder: (folder / "manifest.json").unlink(), "No manifest.json"),
        (lambda folder: [p.unlink() for p in (folder / "suite").iterdir()] and (folder / "suite").rmdir(), "No suite/"),
        (lambda folder: (folder / "manifest.json").write_text("{"), "is not JSON"),
    ],
)
def test_load_reports_a_broken_folder(tmp_path: Path, setup, message: str) -> None:
    """Requirement: A missing manifest, a missing suite or broken JSON gives a clear error."""
    folder = handin_folder(tmp_path)
    setup(folder)
    with pytest.raises(HandInError, match=message):
        HandedInSuite.load(folder)


@pytest.mark.parametrize(
    ("size", "allowed"),
    [
        (SuiteSize(2, 9, 50, 0), Verdict(True)),
        (SuiteSize(3, 3, 10, 0), Verdict(False, "over the limit of tests")),
        (SuiteSize(2, 2, 51, 0), Verdict(False, "over the limit of lines")),
        (SuiteSize(2, 2, 10, 1), Verdict(False, "over the limit of lines over 140 characters")),
        (SuiteSize(2), Verdict.pending("size not counted: lines, lines over 140 characters")),
        (SuiteSize(None, 2, 10, 0), Verdict.pending("size not counted: tests")),
        (SuiteSize(2, 2, 10, None, 145), Verdict(False, "over the limit of lines over 140 characters")),
        (SuiteSize(2, 2, 10, 0, 145), Verdict(False, "over the limit of lines over 140 characters")),
        (SuiteSize(2, 2, 10, None, 88), Verdict(True)),
        (SuiteSize(2, 2, 10, 0, kit_passed=False), Verdict(True)),
        (SuiteSize(3, 2, 10, 0, kit_passed=True), Verdict(False, "over the limit of tests")),
        (SuiteSize(2, 2, None, 0, kit_passed=True), Verdict.pending("size not counted: lines")),
    ],
)
def test_limits(size: SuiteSize, allowed: Verdict) -> None:
    """Requirement: A known breach fails, an unknown size is pending, a known longest line beats a count.

    The verdict of a kit size script decides nothing either way.
    """
    assert SizeLimits(2, 50).allows(size) == allowed


def test_case_limit_is_separate_from_tests() -> None:
    """Requirement: Eight methods with nine cases break a limit of eight cases."""
    limits = SizeLimits(8, 242, cases=8)
    assert limits.allows(SuiteSize(8, 9, 200, 0)) == Verdict(False, "over the limit of cases")
    assert limits.allows(SuiteSize(8, None, 200, 0)) == Verdict.pending("size not counted: cases")


def test_score_handin_says_live_scoring_is_not_supported(tmp_path: Path) -> None:
    """Requirement: score-handin checks the folder, then every system answers that live scoring is not supported."""
    with pytest.raises(UnsupportedSystemError, match="petstore: live scoring of a handed in suite is not supported"):
        main(["score-handin", str(handin_folder(tmp_path))])


@pytest.mark.parametrize(
    ("line_length", "size", "allowed"),
    [
        (120, SuiteSize(1, 1, 20, 0), Verdict.pending("size not counted: lines over 120 characters")),
        (120, SuiteSize(1, 1, 20, 0, 130), Verdict(False, "over the limit of lines over 120 characters")),
        (160, SuiteSize(1, 1, 20, 1), Verdict.pending("size not counted: lines over 160 characters")),
        (160, SuiteSize(1, 1, 20, 1, 145), Verdict(True)),
        (140, SuiteSize(1, 1, 20, 0), Verdict(True)),
    ],
)
def test_a_count_over_140_decides_only_a_limit_of_140(line_length: int, size: SuiteSize, allowed: Verdict) -> None:
    """Requirement: The kits count lines over 140, so another limit needs the longest line or stays pending."""
    assert SizeLimits(1, 50, line_length=line_length).allows(size) == allowed
