import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite import ruby
from lesstests.suite.layout import SuiteRecording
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
    report, pick = tmp_path / "report.xml", tmp_path / "pick.txt"
    pick.write_text("\n".join(ids))
    flags = ["--rspec"] if framework == "rspec" else []
    monkeypatch.setattr(sys, "argv", ["ruby", *flags, "--file", str(pick), "--report", str(report), "pets.rb"])
    assert ruby.main() == 1
    assert JUnitReport(report).red(ids, JUnitIds()) == set(ids[1:])


@pytest.mark.parametrize("mode", ["parallel", "empty", "overlap", "duplicate", "wrong_status", "partial", "no_calls"])
def test_rails_refuses_unsafe_recordings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr(subprocess, "run", _rails)
    monkeypatch.setenv("RUN_MODE", mode)
    with pytest.raises(ValueError):
        RailsTests("minitest", ["api.rb"]).record(tmp_path / "run")
    assert not (tmp_path / "run/suite.jsonl").exists()


def test_an_example_that_passed_on_a_retry_says_so_in_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        result = _rails(command, env=env, check=check)
        marks = Path(env["LESSTESTS_RUBY_RUN"]) / "marks.jsonl"
        marks.write_text(marks.read_text().replace('"passed"}', '"passed", "retried": true}'))
        return result

    monkeypatch.setattr(subprocess, "run", run)
    runner = RailsTests("rspec", ["pets.rb"])
    assert runner.run(RSPEC, tmp_path / "report.xml") == 1
    assert JUnitReport(tmp_path / "report.xml").retried(RSPEC, JUnitIds()) == RSPEC[:1]
    runner.record(tmp_path / "run")
    assert SuiteRecording.load(tmp_path / "run/suite.jsonl").retried == RSPEC[:1]


def test_rails_names_the_test_that_ran_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: A retry plugin that runs a Minitest test again gets a message that says what to do."""
    monkeypatch.setattr(subprocess, "run", _rails)
    monkeypatch.setenv("RUN_MODE", "duplicate")
    with pytest.raises(ValueError, match=r"Api::PetsTest#test_get/#name ran twice. Turn retries off"):
        RailsTests("minitest", ["api.rb"]).record(tmp_path / "run")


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
    errors = title.end_with?("retried") ? {retry_exceptions: [RuntimeError.new]} : {retry_exceptions: []}
    OpenStruct.new(id: id, full_description: title, execution_result: OpenStruct.new(status: :passed), metadata: errors)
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
        return launch(["ruby", "--disable-gems", "-I", str(tmp_path), *command[5:]], env=env, check=check)

    monkeypatch.setattr(subprocess, "run", run)
    runner, report = RailsTests("rspec", ["a_spec.rb"]), tmp_path / "report.xml"
    place = "./a_spec.rb[1:2]"
    monkeypatch.setenv("EXAMPLES", json.dumps([[place, "Pets  [new]\nadd a 猫"]]))
    for test in (f"rspec#{place} Pets [new] add a 猫", f"rspec#{place}"):
        assert runner.run([test], report) == 0
        assert JUnitReport(report).red([test], JUnitIds()) == set()
        report.unlink()
    monkeypatch.setenv("EXAMPLES", json.dumps([[place, "Pets retried"]]))
    assert runner.run([f"rspec#{place} Pets retried"], report) == 0
    assert JUnitReport(report).retried([f"rspec#{place} Pets retried"], JUnitIds()) == [f"rspec#{place} Pets retried"]
    report.unlink()
    monkeypatch.setenv("EXAMPLES", json.dumps([[place, "Pets delete"]]))
    with pytest.raises(ValueError, match="Record again if the tests changed"):
        runner.run([f"rspec#{place} Pets [new] add a 猫"], report)
    assert not report.exists()


RACK_TEST = """
require "rack/test"
require "minitest"
class PetsTest < Minitest::Test
  include Rack::Test::Methods
  def self.test_order = :alpha
  def self.run_order = :alpha # The name in Minitest 6.
  # The app reads the input and changes the path, as a mounted app does.
  def app
    lambda do |env|
      sent = env["rack.input"]&.read.to_s
      path = env["PATH_INFO"]
      env["PATH_INFO"] = "/changed"
      raise "broken" if path == "/broken"
      throw :done, "early" if path == "/leave"
      [path == "/none" ? 404 : 200, {"content-type" => "text/plain"}, [path + sent]]
    end
  end
  def test_1get
    get "/pets", "name" => "Tom"
    assert_equal "/pets", last_response.body
  end
  def test_2add
    post "/pets", '{"name":"Tom"}', "CONTENT_TYPE" => "application/json"
    get "/none"
    assert_equal 404, last_response.status
  end
  def test_3raise
    assert_raises(RuntimeError) { get "/broken" }
  end
  def test_4leave
    assert_equal "early", catch(:done) { get "/leave" }
  end
end
"""


def _has_rack() -> bool:
    command = ["ruby", "-e", 'require "rack/test"; require "minitest"']
    return shutil.which("ruby") is not None and not subprocess.run(command, capture_output=True, check=False).returncode


def _rack_project(folder: Path, monkeypatch: pytest.MonkeyPatch, tests: str) -> RailsTests:
    (folder / "bundle").write_text('#!/bin/sh\nshift\nexec "$@"\n')
    (folder / "bundle").chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=os.pathsep)
    (folder / "pets_test.rb").write_text(tests)
    monkeypatch.chdir(folder)
    return RailsTests("minitest", ["pets_test.rb"], rack=True)


@pytest.mark.skipif(not _has_rack(), reason="needs Ruby with rack-test and Minitest")
def test_rack_calls_are_recorded_and_repaired_without_rails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _rack_project(tmp_path, monkeypatch, RACK_TEST)
    assert runner.record(tmp_path / "run") == 0
    head, *calls = map(json.loads, (tmp_path / "run/suite.jsonl").read_text().splitlines())
    ids = ["PetsTest#test_1get", "PetsTest#test_2add", "PetsTest#test_3raise", "PetsTest#test_4leave"]
    assert (head["tests"], head["unanswered"]) == (ids, 2)
    assert [(call["method"], call["target"], call["status"]) for call in calls] == [
        ("GET", "/pets?name=Tom", 200),
        ("POST", "/pets", 200),
        ("GET", "/none", 404),
        ("GET", "/broken", None),
        ("GET", "/leave", None),
    ]
    assert base64.b64decode(calls[1]["request_body"]) == b'{"name":"Tom"}'
    assert base64.b64decode(calls[1]["answer_body"]) == b'/pets{"name":"Tom"}'
    assert runner.run(ids[1:], tmp_path / "report.xml") == 0


@pytest.mark.skipif(not _has_rack(), reason="needs Ruby with rack-test and Minitest")
def test_a_rack_call_on_another_thread_refuses_the_recording(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: Nobody knows which test owns such a request, also when the test itself stays green."""
    tests = RACK_TEST.replace(
        "def test_1get\n", 'def test_0thread = (Thread.new { get "/pets" }.join rescue nil)\n  def test_1get\n'
    )
    runner = _rack_project(tmp_path, monkeypatch, tests)
    with pytest.raises(ValueError, match="background requests"):
        runner.record(tmp_path / "run")


@pytest.mark.parametrize(("rack", "hint"), [(False, "Add --rack"), (True, "Check the test files")])
def test_a_run_without_requests_names_the_next_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rack: bool, hint: str
) -> None:
    def run(command: list[str], *, env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        assert (env.get("LESSTESTS_RUBY_RACK"), env.get("RACK_ENV")) == (("1", "test") if rack else (None, None))
        return _rails(command, env=env, check=check)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("RUN_MODE", "no_calls")
    monkeypatch.delenv("RACK_ENV", raising=False)
    monkeypatch.setenv("LESSTESTS_RUBY_RACK", "1")
    with pytest.raises(ValueError, match=hint):
        RailsTests("minitest", ["api.rb"], rack=rack).record(tmp_path / "run")


@pytest.mark.skipif(not _has_rack(), reason="needs Ruby with rack-test and Minitest")
def test_a_gem_that_wraps_the_run_of_a_test_does_not_count_it_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Requirement: The gem minitest-reporters replaces `run` by alias. Recording and repair still work."""
    wrap = """
class Minitest::Test
  def run_with_hooks(*args) = run_without_hooks(*args)
  alias_method :run_without_hooks, :run
  alias_method :run, :run_with_hooks
end
"""
    runner = _rack_project(tmp_path, monkeypatch, RACK_TEST + wrap)
    assert runner.record(tmp_path / "run") == 0
    assert runner.run(["PetsTest#test_1get", "PetsTest#test_2add"], tmp_path / "report.xml") == 0


@pytest.mark.skipif(not _has_rack(), reason="needs Ruby with rack-test and Minitest")
def test_a_space_after_a_test_name_does_not_stop_the_recording(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Requirement: A helper can define names such as `test_method: pets `. The id drops the last space."""
    spaced = """
class PetsTest
  define_method("test_method: pets ") { get "/pets/2" }
end
"""
    runner = _rack_project(tmp_path, monkeypatch, RACK_TEST + spaced)
    assert runner.record(tmp_path / "run") == 0
    marks = [json.loads(line)["test"] for line in (tmp_path / "run" / "marks.jsonl").read_text().splitlines()]
    assert "PetsTest#test_method: pets" in marks
    assert runner.run(["PetsTest#test_method: pets", "PetsTest#test_1get"], tmp_path / "report.xml") == 0
