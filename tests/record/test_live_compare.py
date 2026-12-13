import json
from pathlib import Path

import pytest

from lesstests.record.compare import LiveComparison


def record(folder: Path, text: str, target: str = "/") -> Path:
    folder.mkdir()
    (folder / "tests").mkdir()
    request = {"method": "GET", "target": target}
    response = {"status": 200, "body": {"text": text}}
    row = {"test": "demo.case", "outcome": "passed", "exchanges": [{"request": request, "response": response}]}
    (folder / "tests/demo.case.json").write_text(json.dumps(row))
    return folder


def test_only_control_variable_fields_can_change(tmp_path: Path):
    a = record(tmp_path / "a", '{"stamp":1,"id":2}')
    b = record(tmp_path / "b", '{"stamp":2,"id":2}')
    live = record(tmp_path / "live", '{"stamp":3,"id":3}')
    result = LiveComparison.compare(a, b, live, {"demo.case"}, a)[0]
    assert result["unstable"] and result["mask_count"] == 1
    assert result["checks"]["first"] == dict(outcome=True, sequence=True, body=False, site=True)
    assert all(LiveComparison.compare(a, b, a, {"demo.case"}, a)[0]["checks"]["second"].values())


def test_pick_rejects_duplicate_and_unknown_identifiers(tmp_path: Path):
    pick = tmp_path / "pick"
    pick.write_text("demo.case\ndemo.case\n")
    with pytest.raises(ValueError, match="Invalid pick"):
        LiveComparison.names(pick)
    a = record(tmp_path / "a", "OK")
    with pytest.raises(ValueError, match="identifiers differ"):
        LiveComparison.compare(a, a, a, {"extra"}, a)
