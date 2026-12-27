import json
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest
from fake_restcov import FakeRestCov

from lesstests import cli
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.select.selection import Budget
from lesstests.select.selection_comparison import SelectionStudy
from lesstests.subject.java import JavaTest, Outcome


@pytest.fixture
def saved(tmp_path: Path) -> Recording:
    recording = Recording(tmp_path / "rec")
    spec = tmp_path / "api.json"
    spec.write_text(json.dumps({"paths": {"/pets": {"get": {}}}}))
    recording.write_meta({"spec": str(spec)})
    headers = Headers((("X-Tag", "one"), ("X-Tag", "two")))
    exchange = Exchange(HttpRequest("GET", "/pets", headers, Body()), HttpResponse(200, "OK", Headers(), Body(b"{}")))
    for name in ("a", "b"):
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1, [exchange]))
    return recording


def _files(folder: Path) -> dict[Path, bytes]:
    return {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.mark.parametrize("options", [["--budgets", "50", "--draws", "1"], ["--objective", "tests"]])
def test_selection_archives_restore_independent_inputs(saved: Recording, tmp_path: Path, options: list[str]) -> None:
    before = _files(saved.folder)
    fake = FakeRestCov()
    with patch("lesstests.coverage.restcov.RestCov", return_value=fake):
        common = ["--recording", str(saved.folder), "--restcov", "fake"]
        cli.main(["coverage", *common])
        fake.measured.clear()
        cli.main(["select", *common, *options])
    assert fake.measured
    for logs in fake.measured:
        assert not logs.exists()
        with tarfile.open(logs.parent / f"{logs.name}.tar.gz") as archive:
            archive.extractall(tmp_path, filter="data")
        restored = tmp_path / logs.name
        assert _files(restored)
        for path, data in _files(restored).items():
            assert data == before[Path("restcov-logs") / path]
        next(restored.rglob("*-request.txt")).write_text("changed")
    assert all((saved.folder / path).read_bytes() == data for path, data in before.items())


def test_failed_checks_and_failed_packing_leave_readable_copies(saved: Recording, tmp_path: Path) -> None:
    fake = FakeRestCov()
    coverage = SuiteCoverage.measure(saved, fake, tmp_path / "coverage")
    study = SelectionStudy(saved, coverage, fake, [Budget(0.5)], 1, 1)
    tests = list(coverage.per_test)
    out = tmp_path / "out"
    logs = out / "logs" / "picked"
    archive = logs.parent / "picked.tar.gz"
    study._check("picked", tests, coverage.full, out)
    original = archive.read_bytes()
    with pytest.raises(ValueError, match="joined items"):
        study._check("picked", tests, CoverageSet(), out)
    assert _files(logs) == _files(saved.logs_folder)
    with (
        patch.object(tarfile.TarFile, "add", side_effect=OSError("disk full")),
        pytest.raises(OSError, match="disk full"),
    ):
        study._check("picked", tests, coverage.full, out)
    assert _files(logs) == _files(saved.logs_folder)
    assert archive.read_bytes() == original
    study._check("picked", tests[:1], coverage.full, out)
    with tarfile.open(archive) as packed:
        assert {Path(name).parts[1] for name in packed.getnames() if "/" in name} == {tests[0].id}
    assert not logs.exists()
