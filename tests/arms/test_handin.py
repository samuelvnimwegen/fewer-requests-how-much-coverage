import json
from pathlib import Path

import pytest
from fake_arms import handin_folder, manifest

from lesstests.arms.handin import BlindLevel, HandedInSuite, HandInError, Manifest, Origin, SizeLimits, SuiteSize


def test_load_reads_every_field(tmp_path: Path) -> None:
    """Requirement: A handed in folder loads into a manifest with its level, limits and fault set origins."""
    handin = HandedInSuite.load(handin_folder(tmp_path))
    found = handin.manifest
    assert handin.name == "petstore-opus-1"
    assert handin.suite == tmp_path / "handin" / "suite"
    assert found.level is BlindLevel.COULD_NOT
    assert found.limits == SizeLimits(2, 50, 140)
    assert found.size == SuiteSize(2, 40, 90)
    assert [(ref.name, ref.origin, ref.decides) for ref in found.fault_sets] == [
        ("answers", Origin.MADE_HERE, True),
        ("benchmark", Origin.PUBLIC, False),
    ]
    assert found.tests == ("blind.PetTest#a", "blind.PetTest#b")
    assert found.target == "src/test/java/blind"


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


def test_manifest_rejects_twin_fault_sets_and_bad_tests() -> None:
    """Requirement: Fault set names are unique and tests are ids."""
    twin = {"name": "answers", "origin": "public", "made_by": "x"}
    with pytest.raises(HandInError, match="names must be unique"):
        Manifest.from_dict(manifest(fault_sets=[twin, twin]))
    with pytest.raises(HandInError, match="test ids as text"):
        Manifest.from_dict(manifest(tests=[1]))
    with pytest.raises(HandInError, match="must be a JSON object"):
        Manifest.from_dict([])


def test_optional_fields_default() -> None:
    """Requirement: Lines, target and tests may be missing, and the line length defaults to 140."""
    found = Manifest.from_dict(manifest(size={"tests": 3}, tests=None, target=None))
    assert found.size == SuiteSize(3, None, None)
    assert found.tests == ()
    assert found.target is None
    assert found.limits.line_length == 140


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        (lambda folder: (folder / "manifest.json").unlink(), "No manifest.json"),
        (lambda folder: [p.unlink() for p in (folder / "suite").iterdir()] and (folder / "suite").rmdir(), "No suite/"),
        (lambda folder: (folder / "manifest.json").write_text("{"), "is not JSON"),
        (lambda folder: (folder / "manifest.json").write_text(json.dumps(manifest(tests=["a"]))), "lists 1 tests"),
    ],
)
def test_load_reports_a_broken_folder(tmp_path: Path, setup, message: str) -> None:
    """Requirement: A missing manifest, missing suite, broken JSON or a wrong test count gives a clear error."""
    folder = handin_folder(tmp_path)
    setup(folder)
    with pytest.raises(HandInError, match=message):
        HandedInSuite.load(folder)


@pytest.mark.parametrize(
    ("size", "allowed"),
    [
        (SuiteSize(2, 50, 140), True),
        (SuiteSize(3, 10, 10), False),
        (SuiteSize(2, 51, 10), False),
        (SuiteSize(2, 10, 141), False),
        (SuiteSize(2), None),
        (SuiteSize(3), False),
    ],
)
def test_limits(size: SuiteSize, allowed: bool | None) -> None:
    """Requirement: A known breach fails, an unknown size stays unknown."""
    assert SizeLimits(2, 50).allows(size) is allowed
