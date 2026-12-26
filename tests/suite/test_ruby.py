import json
import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.ruby import RailsTests

MINITEST = ["Api::PetsTest#test_get/#name", "Api::PetsTest#test_add_猫", "Api::PetsTest#test_skip"]
RSPEC = [f"rspec#./spec/requests/pets_spec.rb[1:{n}]" for n in range(1, 4)]


def _rails(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
    assert command[:5] == ["bundle", "exec", "ruby", "-Itest", "-Ispec"]
    assert Path(command[5]).is_file()
    assert env["RAILS_ENV"] == "test" and env["PARALLEL_WORKERS"] == "1"
    folder = Path(env["LESSTESTS_RUBY_RUN"])
    mode = env.get("RUN_MODE", "")
    ids = MINITEST if command[6] == "minitest" else RSPEC
    if mode == "empty":
        return subprocess.CompletedProcess(command, 0)
    if mode == "parallel":
        (folder / "invalid").touch()
    if mode != "partial":
        (folder / "complete").write_text(str(len(ids)))
    if mode == "fail_fast":
        ids = ids[:2]
    if mode == "duplicate":
        ids = ids[:1] * 3
    with (folder / "marks.jsonl").open("w") as stream:
        for i, test in enumerate(ids):
            outcome = ["passed", "failed", "skipped"][i]
            end = i * 10 + (15 if mode == "overlap" else 5)
            stream.write(json.dumps(dict(test=test, start_ns=i * 10, end_ns=end, outcome=outcome)) + "\n")
    if mode != "no_calls" and not (folder / "pick").exists():
        call = dict(method="POST", target="/pets", status=201, request_body="e30=", answer_body="")
        (folder / "exchanges.jsonl").write_text("".join(json.dumps(dict(call, ns=t)) + "\n" for t in (2, 6, 11)))
    return subprocess.CompletedProcess(command, 0 if mode == "wrong_status" else 1)


@pytest.mark.parametrize(("framework", "ids"), [("minitest", MINITEST), ("rspec", RSPEC)])
def test_rails_recording_and_repair_share_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, framework: str, ids: list[str]
) -> None:
    monkeypatch.setattr(subprocess, "run", _rails)
    monkeypatch.setenv("PARALLEL_WORKERS", "4")
    monkeypatch.setenv("RAILS_ENV", "development")
    runner = RailsTests(framework, ["pets.rb"])
    output = tmp_path / "run"
    assert runner.record(output) == 1
    head, *calls = map(json.loads, (output / "suite.jsonl").read_text().splitlines())
    assert head["tests"] == ids
    assert head["unowned"] == 1
    assert [call["test"] for call in calls] == ids[:2]
    assert list(head["outcomes"].values()) == ["passed", "failed", "skipped"]
    with pytest.raises(FileExistsError):
        runner.record(output)
    report = tmp_path / "report.xml"
    assert runner.run(ids, report) == 1
    assert JUnitReport(report).red(ids, JUnitIds()) == set(ids[1:])


@pytest.mark.parametrize("mode", ["parallel", "empty", "overlap", "duplicate", "wrong_status", "partial", "no_calls"])
def test_rails_refuses_unsafe_recordings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr(subprocess, "run", _rails)
    monkeypatch.setenv("RUN_MODE", mode)
    with pytest.raises(ValueError):
        RailsTests("minitest", ["api.rb"]).record(tmp_path / "run")
    assert not (tmp_path / "run/suite.jsonl").exists()


@pytest.mark.parametrize("ids", [MINITEST[::-1], MINITEST[:1], MINITEST + ["Other#test_one"]])
def test_rails_refuses_a_different_order_extra_or_missing_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ids: list[str]
) -> None:
    monkeypatch.setattr(subprocess, "run", _rails)
    report = tmp_path / "report.xml"
    with pytest.raises(ValueError, match="order"):
        RailsTests("minitest", ["api.rb"]).run(ids, report)
    assert not report.exists()


@pytest.mark.parametrize(
    ("framework", "ids"),
    [
        ("minitest", []),
        ("minitest", ["A#foo", "A#foo"]),
        ("minitest", ["A#test\nmore"]),
        ("minitest", ["test"]),
        ("minitest", RSPEC),
        ("rspec", MINITEST),
        ("rspec", ["rspec#--help"]),
        ("rspec", ["rspec#./spec/whole_file_spec.rb"]),
    ],
)
def test_rails_rejects_bad_lists_before_launching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, framework: str, ids: list[str]
) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("unexpected launch"))
    with pytest.raises(ValueError):
        RailsTests(framework, ["api.rb"]).run(ids, tmp_path / "report.xml")


def test_rails_reports_unanswered_requests_without_inventing_a_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        result = _rails(command, env=env, check=check)
        path = Path(env["LESSTESTS_RUBY_RUN"]) / "exchanges.jsonl"
        path.write_text(json.dumps({"ns": 1, "error": "Rails request raised"}) + "\n")
        return result

    monkeypatch.setattr(subprocess, "run", run)
    output = tmp_path / "run"
    assert RailsTests("rspec", ["pets_spec.rb"]).record(output) == 1
    assert "1 with no answer" in capsys.readouterr().out
    assert len((output / "suite.jsonl").read_text().splitlines()) == 1
    assert json.loads((output / "exchanges.jsonl").read_text())["error"] == "Rails request raised"


def test_rspec_fail_fast_can_finish_without_running_every_selected_example(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(subprocess, "run", _rails)
    monkeypatch.setenv("RUN_MODE", "fail_fast")
    with pytest.raises(ValueError, match="RSpec stopped early"):
        RailsTests("rspec", ["api_spec.rb"]).record(tmp_path / "run")
    assert not (tmp_path / "run/suite.jsonl").exists()


# The few parts of RSpec that the helper uses. No gem is needed.
RSPEC_STUB = """
require "ostruct"
module RSpec
  EXAMPLES = JSON.parse(ENV.fetch("EXAMPLES")).map do |id, title|
    OpenStruct.new(id: id, full_description: title, execution_result: OpenStruct.new(status: :passed))
  end
  def self.configuration = OpenStruct.new(reporter: self)
  def self.register_listener(listener, *) = @listener = listener
  def self.run(paths)
    @ran = EXAMPLES.select { |example| paths.include?(example.id) }
    @ran.each do |example|
      @listener.example_started(OpenStruct.new(example: example))
      @listener.example_finished(OpenStruct.new(example: example))
    end
    0
  end
  def self.world = OpenStruct.new(example_count: @ran.size, non_example_failure: false)
  module Core
    Runner = RSpec
  end
end
"""


@pytest.mark.skipif(not shutil.which("ruby"), reason="Needs Ruby")
def test_an_example_that_took_the_number_of_a_picked_one_gives_no_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: An edited spec file must not turn a pick into a green run of another example."""
    (tmp_path / "rspec").mkdir()
    (tmp_path / "rspec/core.rb").write_text(RSPEC_STUB)
    (tmp_path / "active_support.rb").write_text("module ActiveSupport\n  def self.on_load(*) = nil\nend\n")
    launch = subprocess.run

    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        return launch(["ruby", "-I", str(tmp_path), *command[5:]], env=env, check=check)

    monkeypatch.setattr(subprocess, "run", run)
    runner, report = RailsTests("rspec", ["a_spec.rb"]), tmp_path / "report.xml"
    place = "./a_spec.rb[1:2]"
    monkeypatch.setenv("EXAMPLES", json.dumps([[place, "Pets  [new]\nadd a 猫"]]))
    for test in (f"rspec#{place} Pets [new] add a 猫", f"rspec#{place}"):
        assert runner.run([test], report) == 0
        assert JUnitReport(report).red([test], JUnitIds()) == set()
        report.unlink()
    monkeypatch.setenv("EXAMPLES", json.dumps([[place, "Pets delete"]]))
    with pytest.raises(ValueError, match="Record again if the tests changed"):
        runner.run([f"rspec#{place} Pets [new] add a 猫"], report)
    assert not report.exists()
