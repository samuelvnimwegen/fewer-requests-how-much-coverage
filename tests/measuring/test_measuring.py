"""Checks for response edits, fault counts, timing and comparisons."""

import gzip
import json
import random
from argparse import Namespace
from dataclasses import replace
from pathlib import Path
from unittest.mock import call, patch

import pytest

from lesstests.commands.bench import BenchCommand
from lesstests.commands.compare import CompareCommand
from lesstests.commands.faults import FaultsCommand
from lesstests.items.routes import LearnedRoutes
from lesstests.measuring.response_faults import ResponseFault
from lesstests.running.suite_runner import SuiteRunner
from lesstests.traffic.http_exchange import Exchange, HttpRequest, HttpResponse
from lesstests.traffic.recording import Outcome, RecordedTest, SuiteRecording


class TestMeasuring:
    """Check the commands against small recordings."""

    request = HttpRequest("GET", "/books/1")
    answer = HttpResponse(200, body=b'{"count":2}')
    exchange = Exchange(request, answer)

    def test_compressed_edits(self) -> None:
        """Every matching list entry changes, while other routes and statuses stay intact."""
        data = b'{"books":[{"id":"A0!"},{"id":3},{"id":"!"}]}'
        headers = (("Content-Encoding", "gzip"), ("content-length", "99"), ("Content-Type", "application/json"))
        answer = HttpResponse(200, body=gzip.compress(data), headers=headers)
        exchange = Exchange(HttpRequest("GET", "/books/2"), answer)
        routes = LearnedRoutes([self.exchange])
        fault = ResponseFault("GET /books/{}", 200, "wrong id", ("books", None, "id"))
        edited = fault.change(routes, exchange)
        assert edited.headers == (headers[-1],)
        assert edited.json == {"books": [{"id": "A1!"}, {"id": 4}, {"id": "!1"}]}
        assert replace(fault, kind="missing field").change(routes, exchange).json == {"books": [{}, {}, {}]}
        assert replace(fault, kind="empty list", path=("books",)).change(routes, exchange).json == {"books": []}
        assert replace(fault, route="POST /books/{}").change(routes, exchange) is answer
        assert replace(fault, status=404).change(routes, exchange) is answer

    def test_scalar_edits(self) -> None:
        """A wrong value keeps its type and an error status becomes a success."""
        routes = LearnedRoutes([self.exchange])
        fault = ResponseFault("GET /books/{}", 404)
        for original, changed in [(True, False), (2.5, 3.5), ("changed", "other"), ("books", "changed")]:
            exchange = Exchange(self.request, HttpResponse(404, body=json.dumps(original).encode()))
            assert fault.change(routes, exchange).status == 200
            value = replace(fault, kind="wrong value").change(routes, exchange).json
            assert type(value) is type(original)
            assert value == changed

    def test_draw(self) -> None:
        """The seed reproduces a sample across routes and kinds without repeats."""
        faults = [ResponseFault(route, 200, kind) for route in ("a", "b", "c") for kind in ("x", "y", "z")]
        draw = list(FaultsCommand._draw(faults.copy(), random.Random(9), 3))
        assert draw == list(FaultsCommand._draw(faults, random.Random(9), 3))
        assert len({fault.route for fault in draw}) == len({fault.kind for fault in draw}) == 3

    def test_fault_counts(self, tmp_path: Path) -> None:
        """Only newly failing tests count, and a repaired pick replaces the first pick."""
        strong = RecordedTest("strong", exchanges=[self.exchange])
        weak = RecordedTest("weak", exchanges=[self.exchange])
        failed = RecordedTest("failed", Outcome.FAILED)
        settings = {"command": ["pytest"], "upstream": "localhost"}
        SuiteRecording([strong, weak, failed], settings).save(tmp_path)
        (tmp_path / "kept.txt").write_text("strong\n")
        (tmp_path / "repaired.txt").write_text("weak\n")
        red = replace(strong, outcome=Outcome.FAILED)
        with patch.object(SuiteRunner, "run", return_value=SuiteRecording([red, failed])) as run:
            assert FaultsCommand().run(Namespace(recording=tmp_path, count=10, seed=2)) == 0
        assert run.call_count == 3
        answers = [trial.kwargs["change"](self.exchange) for trial in run.call_args_list]
        assert sorted(answer.status for answer in answers) == [200, 200, 400]
        assert {"count": 3} in [answer.json for answer in answers]
        report = json.loads((tmp_path / "faults.json").read_text())
        assert (report["count"], report["full"], report["pick"]) == (3, 3, 0)
        assert all(trial["caught_by"] == ["strong"] for trial in report["faults"])
        assert 0 < report["random_mean"] < 3

    def test_bench(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """The full warmup stays out of the medians and each list goes first in one round."""
        test = RecordedTest("one", exchanges=[self.exchange])
        full = SuiteRecording([test, replace(test, name="two")], {"command": ["pytest"], "upstream": "localhost"}, 8, 2)
        pick = SuiteRecording([test], seconds=2, resets=1)
        full.save(tmp_path)
        (tmp_path / "kept.txt").write_text("one\n")
        runs = [replace(full, seconds=100), full, pick, pick, replace(full, seconds=12)]
        with patch.object(SuiteRunner, "run", side_effect=runs) as run:
            assert BenchCommand().run(Namespace(recording=tmp_path, rounds=2)) == 0
        both, one = call(only=None), call(only=["one"])
        assert run.call_args_list == [call(), both, one, one, both]
        output = capsys.readouterr().out
        assert "seconds: full 10, pick 2, saved 8 (80.0%)" in output
        for unit in ("requests", "resets"):
            assert f"{unit}: full 2, pick 1, saved 1 (50.0%)" in output

    def test_compare(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Noise applies only to the same test, call and field, including its list position."""
        args = Namespace(base=tmp_path / "base", other=tmp_path / "other", noise=None, bodies=False)
        command = CompareCommand()
        for folder, body in [(args.base, b"[1,2]"), (args.other, b"[2,2]"), (tmp_path / "noise", b"[3,2]")]:
            exchange = Exchange(self.request, HttpResponse(200, body=body))
            SuiteRecording([RecordedTest("read", exchanges=[exchange, self.exchange])]).save(folder)
        assert command.run(args) == 0
        args.bodies = True
        assert command.run(args) == 1
        args.noise = tmp_path / "noise"
        assert command.run(args) == 0
        other = SuiteRecording.load(args.other)
        other.tests[0].exchanges[0] = Exchange(self.request, HttpResponse(200, body=b"[2,3]"))
        other.save(args.other)
        assert command.run(args) == 1
        assert "read: JSON fields differ" in capsys.readouterr().out

    def test_calls_and_outcomes(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        """Missing tests, changed outcomes and reordered calls count even without body checks."""
        args = Namespace(base=tmp_path / "base", other=tmp_path / "other", noise=None, bodies=False)
        second = Exchange(HttpRequest("POST", "/books"), HttpResponse(201))
        test = RecordedTest("read", exchanges=[self.exchange, second])
        SuiteRecording([test, RecordedTest("lost"), RecordedTest("outcome")]).save(args.base)
        reversed_calls = replace(test, exchanges=[second, self.exchange])
        SuiteRecording([reversed_calls, RecordedTest("outcome", Outcome.FAILED), RecordedTest("new")]).save(args.other)
        assert CompareCommand().run(args) == 1
        assert "4 of 4 tests differ" in capsys.readouterr().out
