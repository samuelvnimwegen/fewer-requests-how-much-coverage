"""Exercise the Ruby recorder with local Rails gems and no network."""

import shutil
import subprocess
from pathlib import Path

import pytest

from lesstests.suite.layout import SuiteRecording
from lesstests.suite.ruby import RailsTests


@pytest.mark.skipif(shutil.which("bundle") is None, reason="needs Bundler and locally installed Rails test gems")
@pytest.mark.parametrize(
    ("framework", "exception"),
    [("minitest", "ArgumentError"), ("rspec", "ArgumentError"), ("minitest", "NotImplementedError")],
)
def test_caught_rails_exception_keeps_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, framework: str, exception: str
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BUNDLE_GEMFILE", raising=False)
    (tmp_path / "Gemfile").write_text(f'gem "actionpack"\ngem "{framework}"\n')
    if subprocess.run(["bundle", "lock", "--local"], check=False).returncode:
        pytest.skip(f"needs locally installed Action Pack and {framework}")
    client = """
require "logger"
require "action_controller"
require "action_dispatch/testing/integration"

def session
  app = lambda do |env|
    raise RAISED, "missing" if env["REQUEST_METHOD"] == "POST"
    [200, {"Content-Type"=>"text/plain"}, ["ok"]]
  end
  ActionDispatch::Integration::Session.new(app)
end

def visit
  client = session
  client.get "/before"
  client.post "/pets?limit=2", params: '{"pet":42}', headers: {"CONTENT_TYPE"=>"application/json"}
end
"""
    examples = {
        "minitest": """
class PetsTest < Minitest::Test
  def test_missing
    error = assert_raises(RAISED) { visit }
    assert_equal "missing", error.message
  end
end
""",
        "rspec": """
RSpec.describe "requests" do
  it "catches a Rack error" do
    expect { visit }.to raise_error(RAISED, "missing")
  end
end
""",
    }
    (tmp_path / "pets.rb").write_text((client + examples[framework]).replace("RAISED", exception))
    runner = RailsTests(framework, ["pets.rb"])
    output = tmp_path / "run"
    assert runner.record(output) == 0
    suite = SuiteRecording.load(output / "suite.jsonl")
    assert suite.unanswered == 1
    assert len(suite.tests) == 1 and suite.passed(suite.tests[0])
    assert [call.target for call in suite.calls] == ["/before", "/pets?limit=2"]
    first, raised = suite.calls
    assert first.status == 200 and first.answer_body == b"ok"
    assert raised.test == suite.tests[0] and raised.method == "POST"
    assert raised.request_body == b'{"pet":42}' and raised.status is None and not raised.answer_body
    assert runner.run(suite.tests, tmp_path / "report.xml") == 0


@pytest.mark.skipif(shutil.which("bundle") is None, reason="needs Bundler and locally installed Rails test gems")
def test_a_throw_or_timeout_out_of_a_request_keeps_the_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BUNDLE_GEMFILE", raising=False)
    (tmp_path / "Gemfile").write_text('gem "actionpack"\ngem "rspec"\n')
    if subprocess.run(["bundle", "lock", "--local"], check=False).returncode:
        pytest.skip("needs locally installed Action Pack and rspec")
    (tmp_path / "pets.rb").write_text("""
require "timeout"
require "logger"
require "action_controller"
require "action_dispatch/testing/integration"

RSpec.describe "requests" do
  let(:client) do
    app = lambda do |env|
      throw :halt if env["PATH_INFO"] == "/throw"
      sleep 10 if env["PATH_INFO"] == "/slow"
      [200, {"Content-Type"=>"text/plain"}, ["ok"]]
    end
    ActionDispatch::Integration::Session.new(app)
  end
  it("throw") { expect { client.get "/throw" }.to throw_symbol(:halt) }
  it("timeout") { expect { Timeout.timeout(0.2) { client.get "/slow" } }.to raise_error(Timeout::Error) }
  it("answer") { expect(client.get("/ok")).to eq 200 }
end
""")
    output = tmp_path / "run"
    assert RailsTests("rspec", ["pets.rb"]).record(output) == 0
    suite = SuiteRecording.load(output / "suite.jsonl")
    assert [(call.target, call.status) for call in suite.calls] == [("/throw", None), ("/slow", None), ("/ok", 200)]
    assert [call.test for call in suite.calls] == suite.tests
