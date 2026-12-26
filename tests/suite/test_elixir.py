import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lesstests.repair.runner import JUnitIds, JUnitReport
from lesstests.suite.elixir import HOOK, PhoenixTests, main
from lesstests.suite.layout import Call, SuiteRecording

ONE = "test/pets_test.exs:8#PetsTest.test list # pets"
TWO = "test/pets_test.exs:12#PetsTest.test create"
SKIP = "test/pets_test.exs:16#PetsTest.test optional"
CALL = Call(ONE, "GET", "/pets?filter=a%20b", 200, b"", b'{"value":1}')
POST = Call(TWO, "POST", "/pets", 400, b'{"pet":true}', b"\x00\xff")
PASS = [["owner", ONE], "request", CALL.to_dict(), ["passed", ONE]]
FAIL = [["owner", TWO], "request", POST.to_dict(), ["failed", TWO]]


def write_events(path: Path, events: list[object]) -> Path:
    path.write_text("".join(json.dumps(event) + "\n" for event in events), "utf-8")
    return path


@pytest.mark.parametrize(
    ("events", "code"),
    [
        ([], 0),
        (["done"], 0),
        (PASS, 0),
        ([*PASS, "done"], 2),
        ([*FAIL, "done"], 0),
        ([*FAIL, "done"], 1),
        ([*PASS, "done"], -9),
        ([*PASS, "unknown", "done"], 0),
        ([*PASS, "request", "done"], 0),
        ([*PASS, *PASS, "done"], 0),
        ([["passed", ONE], "done"], 0),
        ([["owner", ONE], "request", POST.to_dict(), ["passed", ONE], "done"], 0),
        ([["owner", ONE], ["owner", TWO], "request", CALL.to_dict(), ["passed", ONE], ["passed", TWO], "done"], 0),
        ([["owner", ONE], "request", ["owner", TWO], "done"], 0),
        ([["owner", ONE], ["owner", TWO], ["passed", TWO], ["passed", ONE], "done"], 0),
    ],
)
def test_incomplete_or_uncertain_recording(tmp_path: Path, events: list[object], code: int) -> None:
    with pytest.raises(ValueError):
        PhoenixTests.read(write_events(tmp_path / "events", events), code)


def fake_mix(monkeypatch: pytest.MonkeyPatch, *, wrong: bool = False) -> list[str]:
    ran: list[str] = []

    def run(command: list[str], env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        assert command[:6] == ["elixir", "-r", str(HOOK), "-S", "mix", "test"]
        assert HOOK.is_file() and env["MIX_ENV"] == "test"
        assert command[command.index("--max-cases") + 1] == "1"
        assert "LessTests.Formatter" in command
        assert not check
        ran.append(command[-1])
        selected = env.get("LESSTESTS_EXPECT")
        skipped = [["skipped", SKIP]]
        by_id = {ONE: PASS, TWO: FAIL, SKIP: skipped}
        events = PASS if wrong else by_id[selected] if selected else [*PASS, *skipped, *FAIL]
        log = Path(env["LESSTESTS_EVENTS"])
        write_events(log, [*events, "done"])
        if os.name == "posix":
            assert log.stat().st_mode & 0o077 == 0
        return subprocess.CompletedProcess(command, 2 if ["failed", TWO] in events else 0)

    monkeypatch.setattr(subprocess, "run", run)
    return ran


def test_record_uses_suite_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = fake_mix(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["elixir", "--out", str(tmp_path), "test/pets_test.exs"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert ran == ["test/pets_test.exs"]
    suite = SuiteRecording.load(tmp_path / "suite.jsonl")
    if os.name == "posix":
        assert (tmp_path / "suite.jsonl").stat().st_mode & 0o077 == 0
    assert suite.tests == [ONE, SKIP, TWO]
    assert suite.calls == [CALL, POST]
    assert suite.outcomes == {ONE: "passed", SKIP: "skipped", TWO: "failed"}


def test_repair_exact_order_and_junit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = fake_mix(monkeypatch)
    report = tmp_path / "report.xml"
    ids = [TWO, SKIP, ONE]
    assert not PhoenixTests.replay(ids, report)
    assert ran == [test.partition("#")[0] for test in ids]
    assert JUnitReport(report).red(ids, JUnitIds()) == {TWO, SKIP}
    if os.name == "posix":
        assert report.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("ids", [[], [ONE, ONE], ["--all.exs:30#name"], ["file.exs:0#name"], ["unknown"], [TWO]])
def test_refuse_ambiguous_or_different_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ids: list[str]
) -> None:
    fake_mix(monkeypatch, wrong=True)
    report = tmp_path / "report.xml"
    with pytest.raises(ValueError):
        PhoenixTests.replay(ids, report)
    assert not report.exists()


ENDPOINT = """
defmodule Json do
  def encode!(list) when is_list(list), do: "[" <> Enum.map_join(list, ",", &encode!/1) <> "]"
  def encode!(nil), do: "null"
  def encode!(map) when is_map(map) do
    "{" <> Enum.map_join(map, ",", fn {key, value} -> encode!(to_string(key)) <> ":" <> encode!(value) end) <> "}"
  end
  def encode!(value), do: inspect(value)
end
defmodule Phoenix do
  def json_library, do: Json
end
defmodule Endpoint do
  def init(opts), do: opts
  def call(%{request_path: "/raise"}, _), do: raise(ArgumentError, "bug")
  def call(%{request_path: "/throw"}, _), do: throw(:bug)
  def call(%{request_path: "/exit"}, _), do: exit(:refused)
  def call(_, _), do: %{status: 200, resp_body: "{}"}
end
send = fn path ->
  conn = %{adapter: {nil, %{req_body: "{}"}}, body_params: %{}, request_path: path, query_string: "", method: "POST"}
  LessTests.call(conn, [])
end
tags = %{file: Path.expand("pets_test.exs"), line: 8, module: PetsTest, test: "test fails"}
LessTests.owner(tags, Endpoint)
ArgumentError = try do send.("/raise") rescue error -> error.__struct__ end
:bug = try do send.("/throw") catch :throw, value -> value end
:refused = try do send.("/exit") catch :exit, value -> value end
send.("/good")
LessTests.write(["passed", LessTests.id(tags)])
LessTests.write("done")
"""


@pytest.mark.skipif(shutil.which("elixir") is None, reason="Elixir is not installed")
def test_an_exception_the_test_catches_is_an_unanswered_request(tmp_path: Path) -> None:
    script, events = tmp_path / "endpoint.exs", tmp_path / "events"
    script.write_text(ENDPOINT, "utf-8")
    env = dict(os.environ, LESSTESTS_EVENTS=str(events))
    subprocess.run(["elixir", "-r", str(HOOK), str(script)], cwd=tmp_path, env=env, check=True)
    suite = PhoenixTests.read(events, 0)
    assert [(call.target, call.status) for call in suite.calls] == [
        ("/raise", None),
        ("/throw", None),
        ("/exit", None),
        ("/good", 200),
    ]
    assert {call.request_body for call in suite.calls} == {b"{}"}


# The ConnCase of a new Phoenix project, with stand ins for Phoenix and its verified routes.
VERIFIED_ROUTES = """
defmodule Endpoint do
  def init(opts), do: opts
  def call(_, _), do: %{status: 200, resp_body: "{}"}
  def path(path), do: "/app" <> path
  def url, do: "http://localhost"
  def config(key, default \\\\ nil), do: {key, default}
  def added_by_a_later_phoenix(a, b, c), do: {a, b, c}
end
defmodule PetsTest do
  use ExUnit.Case
  @endpoint Endpoint
  LessTests.install(__MODULE__)
  def endpoint, do: @endpoint
end
"/app/pets" = PetsTest.endpoint().path("/pets")
"http://localhost" = PetsTest.endpoint().url()
{:otp_app, nil} = PetsTest.endpoint().config(:otp_app)
{:otp_app, 1} = PetsTest.endpoint().config(:otp_app, 1)
{1, 2, 3} = PetsTest.endpoint().added_by_a_later_phoenix(1, 2, 3)
"/app/pets" = Task.await(Task.async(fn -> PetsTest.endpoint().path("/pets") end))
"""
SEND = """
tags = %{file: Path.expand("pets_test.exs"), line: 8, module: PetsTest, test: "test list"}
LessTests.owner(tags, Endpoint)
%{status: 200} = PetsTest.endpoint().call(
  %{adapter: {nil, %{req_body: "{}"}}, body_params: %{}, request_path: "/pets", query_string: "", method: "GET"},
  PetsTest.endpoint().init([])
)
LessTests.write(["passed", LessTests.id(tags)])
LessTests.write("done")
"""


@pytest.mark.skipif(shutil.which("elixir") is None, reason="Elixir is not installed")
def test_the_recording_endpoint_passes_on_every_other_function(tmp_path: Path) -> None:
    script, events = tmp_path / "routes.exs", tmp_path / "events"
    phoenix = ENDPOINT.partition("defmodule Endpoint")[0]
    script.write_text("ExUnit.start(autorun: false)\n" + phoenix + VERIFIED_ROUTES + SEND, "utf-8")
    env = dict(os.environ, LESSTESTS_EVENTS=str(events))
    subprocess.run(["elixir", "-r", str(HOOK), str(script)], cwd=tmp_path, env=env, check=True)
    assert [(call.method, call.target) for call in PhoenixTests.read(events, 0).calls] == [("GET", "/pets")]


def test_a_recording_without_requests_names_the_usual_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def run(command: list[str], env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        write_events(Path(env["LESSTESTS_EVENTS"]), [["owner", ONE], ["passed", ONE], "done"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["elixir", "--out", str(tmp_path / "run"), "test/pets_test.exs"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    error = " ".join(capsys.readouterr().err.split())
    assert "No Phoenix requests recorded." in error
    assert "last line of the quote block" in error and "verified_routes" in error
    assert not (tmp_path / "run/suite.jsonl").exists()
