import json
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from lesstests.share_proxy import PrefixCache
from lesstests.share_replay import Replay
from lesstests.subject.java import JavaTest, Outcome, RunResult


def test_replay_one_reset_for_two_members_and_no_stale_checks(tmp_path: Path):
    service = Mock()
    proxy = MagicMock()
    proxy.cache = PrefixCache()
    proxy.log.take.return_value = ([], [])
    checks = tmp_path / "checks.txt"

    def run(test: JavaTest) -> RunResult:
        assert not checks.exists()
        if test.method == "first":
            checks.write_text("site1\nsite1\n")
        return RunResult(Outcome.PASSED, 0.1, 0)

    members = [{"test": f"Demo.{method}", "prefix_nodes": []} for method in ("first", "second")]
    cost = Replay(service, proxy, Mock(run=run), checks).run([{"members": members}], tmp_path)

    assert cost["resets"] == 1
    assert [group["members"] for group in cost["group_durations"]] == [2]
    first = json.loads((tmp_path / "tests/Demo.first.json").read_text())
    second = json.loads((tmp_path / "tests/Demo.second.json").read_text())
    assert first["checks"] == ["site1", "site1"]
    assert second["checks"] == []
    assert first["outcome"] == second["outcome"] == "passed"
    service.reset.assert_called_once_with()
    service.stop.assert_called_once_with()


def test_replay_retains_timeout_receipt_and_stops_service(tmp_path: Path):
    service = Mock()
    proxy = MagicMock()
    proxy.cache = PrefixCache()
    proxy.log.take.return_value = ([], [])
    runner = Mock()
    runner.run.return_value = RunResult(Outcome.ERROR, 1.0, None)
    members = [{"test": "Demo.first", "prefix_nodes": []}, {"test": "Demo.second", "prefix_nodes": []}]

    with pytest.raises(RuntimeError, match="Demo.first"):
        Replay(service, proxy, runner, tmp_path / "checks.txt").run([{"members": members}], tmp_path)

    receipt = json.loads((tmp_path / "tests/Demo.first.json").read_text())
    assert receipt["timed_out"] is True
    assert not (tmp_path / "tests/Demo.second.json").exists()
    runner.run.assert_called_once_with(JavaTest("Demo", "first"))
    service.stop.assert_called_once_with()
