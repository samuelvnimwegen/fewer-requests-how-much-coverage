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
        ([["owner", ONE], "request", POST.to_dict(), ["passed", ONE], "done"], 0),
        ([["owner", ONE], ["owner", TWO], "request", CALL.to_dict(), ["passed", ONE], ["passed", TWO], "done"], 0),
        ([["owner", ONE], "request", ["owner", TWO], "done"], 0),
        ([["owner", ONE], ["owner", TWO], ["passed", TWO], ["passed", ONE], "done"], 0),
    ],
)
def test_incomplete_or_uncertain_recording(tmp_path: Path, events: list[object], code: int) -> None:
    with pytest.raises(ValueError):
        PhoenixTests.read(write_events(tmp_path / "events", events), code)


def test_a_refused_test_leaves_the_result_of_the_list(tmp_path: Path) -> None:
    log = write_events(tmp_path / "events", [["other", TWO], ["failed", TWO], *PASS, "done"])
    assert PhoenixTests.read(log, 2, strict=True).outcomes == {ONE: "passed"}
    with pytest.raises(ValueError):
        PhoenixTests.read(log, 0, strict=True)


def test_a_late_result_may_stand_inside_the_next_request(tmp_path: Path) -> None:
    late = [["owner", ONE], "request", CALL.to_dict(), ["owner", TWO], "request", ["passed", ONE], POST.to_dict()]
    suite = PhoenixTests.read(write_events(tmp_path / "events", [*late, ["passed", TWO], "done"]), 0)
    assert suite.outcomes == {ONE: "passed", TWO: "passed"}
    assert suite.calls == [CALL, POST]


def test_a_test_without_the_hook_and_without_requests_may_run_along(tmp_path: Path) -> None:
    plain = "test/name_test.exs:3#NameTest.test plain"
    log = write_events(tmp_path / "events", [["passed", plain], *PASS, "done"])
    suite = PhoenixTests.read(log, 0)
    assert suite.tests == [plain, ONE]
    assert suite.calls == [CALL]
    with pytest.raises(ValueError, match="ConnCase hook"):
        PhoenixTests.read(log, 0, strict=True)


def test_a_request_without_an_owner_names_the_test(tmp_path: Path) -> None:
    log = write_events(tmp_path / "events", [*PASS, "unknown", ["failed", TWO], "done"])
    with pytest.raises(ValueError) as error:
        PhoenixTests.read(log, 2)
    assert TWO in str(error.value) and "without the LessTests line" in str(error.value)


def fake_mix(monkeypatch: pytest.MonkeyPatch, *, wrong: bool = False) -> list[str]:
    ran: list[str] = []

    def run(command: list[str], env: dict[str, str], check: bool) -> subprocess.CompletedProcess[bytes]:
        assert command[:6] == ["elixir", "-r", str(HOOK), "-S", "mix", "test"]
        assert HOOK.is_file() and env["MIX_ENV"] == "test"
        assert command[command.index("--max-cases") + 1] == "1"
        assert command[command.index("LessTests.Formatter") - 1] == "--formatter"
        assert not check
        ran.append(command[-1])
        selected = Path(env["LESSTESTS_EXPECT"]).read_text("utf-8") if "LESSTESTS_EXPECT" in env else ""
        skipped = [["skipped", SKIP]]
        by_id = {ONE: PASS, TWO: FAIL, SKIP: skipped}
        events = PASS if wrong else by_id[selected] if selected else [*PASS, *skipped, *FAIL]
        log = Path(env["LESSTESTS_EVENTS"])
        write_events(log, [*events, "done"])
        if os.name == "posix":
            assert log.stat().st_mode & 0o077 == 0
        return subprocess.CompletedProcess(command, 2 if ["failed", TWO] in events else 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(PhoenixTests, "version", staticmethod(lambda: (1, 17)))
    return ran


def one_start(monkeypatch: pytest.MonkeyPatch, version: str, order: list[str]) -> list[list[str]]:
    """Fake a Mix that runs the wanted tests of one start in the given order.

    Returns:
        The file arguments of every start.
    """
    starts: list[list[str]] = []

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        if command == ["elixir", "--short-version"]:
            return subprocess.CompletedProcess(command, 0, version + "\n")
        env = options["env"]
        assert isinstance(env, dict)
        wanted = Path(env["LESSTESTS_EXPECT"]).read_text("utf-8").splitlines()
        starts.append([part for part in command if part.partition(":")[0].endswith("_test.exs")])
        assert ("--max-requires" in command) == (len(wanted) > 1)
        by_id = {ONE: PASS, TWO: FAIL}
        events = [event for test in order if test in wanted for event in by_id[test]]
        write_events(Path(env["LESSTESTS_EVENTS"]), [*events, "done"])
        return subprocess.CompletedProcess(command, 2 if TWO in wanted else 0)

    monkeypatch.setattr(subprocess, "run", run)
    return starts


@pytest.mark.parametrize(
    ("version", "order", "starts"),
    [
        ("1.18.0", [ONE, TWO], [2]),
        ("1.20.5", [ONE, TWO], [2]),
        ("1.20.5", [TWO, ONE], [2, 1, 1]),
        ("1.17.3", [ONE, TWO], [1, 1]),
    ],
)
def test_one_start_runs_the_list_if_mix_keeps_its_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, order: list[str], starts: list[int]
) -> None:
    ran = one_start(monkeypatch, version, order)
    report = tmp_path / "report.xml"
    assert not PhoenixTests.replay([ONE, TWO], report)
    assert [len(paths) for paths in ran] == starts
    first = TWO if version == "1.20.5" else ONE
    assert ran[0][0] == first.partition("#")[0]
    assert JUnitReport(report).red([ONE, TWO], JUnitIds()) == {TWO}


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
defmodule Phoenix.ConnTest do
  def original_dispatch(conn, endpoint, _, _, _), do: endpoint.call(conn, endpoint.init([]))
end
defmodule Unfetched do
  defstruct []
end
defmodule Endpoint do
  def init(opts), do: opts
  def call(%{request_path: "/raise"}, _), do: raise(ArgumentError, "bug")
  def call(%{request_path: "/throw"}, _), do: throw(:bug)
  def call(%{request_path: "/exit"}, _), do: exit(:refused)
  def call(_, []), do: %{status: 200, resp_body: "{}"}
end
send = fn path, params, raw, query ->
  conn = %{
    adapter: {nil, %{req_body: raw}}, body_params: params, request_path: path, query_string: query, method: "POST"
  }
  LessTests.dispatch(conn, Endpoint, :post, path, nil)
end
tags = %{file: Path.expand("pets_test.exs"), line: 8, module: PetsTest, test: "test fails"}
LessTests.owner(tags)
ArgumentError = try do send.("/raise", %{}, "", "") rescue error -> error.__struct__ end
:bug = try do send.("/throw", %{}, "", "") catch :throw, value -> value end
:refused = try do send.("/exit", %{}, "", "") catch :exit, value -> value end
send.("/fields", %{name: "Bo"}, "", "page=2&size=1")
send.("/raw", struct(Unfetched), "name=Bo", "")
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
        ("/fields?page=2&size=1", 200),
        ("/raw", 200),
    ]
    assert [call.request_body for call in suite.calls] == [b"{}"] * 3 + [b'{"name":"Bo"}', b"name=Bo"]


# Stand ins for Phoenix, compiled to files as a dependency is.
CONN_TEST = """
defmodule Phoenix.ConnTest do
  defmacro get(conn, path) do
    quote do: Phoenix.ConnTest.dispatch(unquote(conn), @endpoint, :get, unquote(path))
  end
  def build_conn do
    %{adapter: {nil, %{req_body: ""}}, body_params: %{}, request_path: "/", query_string: "", method: "GET"}
  end
  def dispatch(conn, endpoint, method, path, body \\\\ nil)
  def dispatch(_, nil, _, _, _), do: raise("no @endpoint set in test case")
  def dispatch(conn, endpoint, _, path, _) when is_binary(path) do
    endpoint.call(%{conn | request_path: path}, endpoint.init([]))
  end
  def dispatch(conn, endpoint, _, action, _), do: endpoint.call(conn, endpoint.init(action))
end
defmodule Endpoint do
  def init(opts), do: opts
  def call(_, _), do: %{status: 200, resp_body: "{}"}
end
defmodule Helper do
  import Phoenix.ConnTest
  @endpoint Endpoint
  def log_in(conn), do: get(conn, "/helper")
end
"""
EXUNIT = """
ExUnit.start(formatters: [LessTests.Formatter], max_cases: 1, seed: 0)
defmodule PetsTest do
  use ExUnit.Case
  import Phoenix.ConnTest
  LessTests.install(__MODULE__)
  @endpoint Endpoint
  test "own endpoint", do: get(build_conn(), "/own")
  test "helper", do: Helper.log_in(build_conn())
  test "direct", do: Phoenix.ConnTest.dispatch(build_conn(), Endpoint, :get, "/direct")
  test "action", do: %{status: 200} = get(build_conn(), :index)
end
"""


@pytest.mark.skipif(shutil.which("elixir") is None, reason="Elixir is not installed")
def test_every_conntest_request_is_recorded_whatever_sets_the_endpoint(tmp_path: Path) -> None:
    library, script, events = tmp_path / "library.ex", tmp_path / "pets_test.exs", tmp_path / "events"
    library.write_text(ENDPOINT.partition("defmodule Phoenix.ConnTest")[0] + CONN_TEST, "utf-8")
    script.write_text(EXUNIT, "utf-8")
    subprocess.run(["elixirc", str(library)], cwd=tmp_path, check=True)
    compiled = (tmp_path / "Elixir.Phoenix.ConnTest.beam").read_bytes()
    env = dict(os.environ, LESSTESTS_EVENTS=str(events))
    subprocess.run(["elixir", "-pa", ".", "-r", str(HOOK), str(script)], cwd=tmp_path, env=env, check=True)
    suite = PhoenixTests.read(events, 0)
    assert {(call.test.partition(".test ")[2], call.target) for call in suite.calls} == {
        ("own endpoint", "/own"),
        ("helper", "/helper"),
        ("direct", "/direct"),
    }
    assert len(suite.tests) == 4
    assert (tmp_path / "Elixir.Phoenix.ConnTest.beam").read_bytes() == compiled


# The first test stops the formatter. The endpoint wakes it during the request of the second test.
LATE = """
ExUnit.start(formatters: [LessTests.Formatter], max_cases: 1, seed: 0)
defmodule Formatter do
  def pid do
    Enum.find(Process.list(), fn pid ->
      with {:dictionary, words} <- Process.info(pid, :dictionary) do
        words[:"$initial_call"] == {LessTests.Formatter, :init, 1}
      end
    end)
  end
end
defmodule Slow do
  def init(opts), do: opts
  def call(_, _) do
    :sys.resume(Formatter.pid())
    :sys.get_state(Formatter.pid())
    %{status: 200, resp_body: "{}"}
  end
end
defmodule PetsTest do
  use ExUnit.Case
  import Phoenix.ConnTest
  LessTests.install(__MODULE__)
  @endpoint Slow
  test "first", do: :sys.suspend(Formatter.pid())
  test "second", do: get(build_conn(), "/second")
end
"""


@pytest.mark.skipif(shutil.which("elixir") is None, reason="Elixir is not installed")
def test_exunit_may_report_a_test_after_the_next_one_started(tmp_path: Path) -> None:
    library, script, events = tmp_path / "library.ex", tmp_path / "pets_test.exs", tmp_path / "events"
    library.write_text(ENDPOINT.partition("defmodule Phoenix.ConnTest")[0] + CONN_TEST, "utf-8")
    script.write_text(LATE, "utf-8")
    subprocess.run(["elixirc", str(library)], cwd=tmp_path, check=True)
    env = dict(os.environ, LESSTESTS_EVENTS=str(events))
    subprocess.run(["elixir", "-pa", ".", "-r", str(HOOK), str(script)], cwd=tmp_path, env=env, check=True)
    log = [json.loads(line) for line in events.read_text("utf-8").splitlines()]
    assert log[log.index("request") + 1][0] == "passed"
    suite = PhoenixTests.read(events, 0)
    assert [(call.test.partition(".test ")[2], call.target) for call in suite.calls] == [("second", "/second")]


# A loop gives its tests one line, so Mix cannot select only one of them.
LOOP = """
ExUnit.start(formatters: [LessTests.Formatter], max_cases: 1, seed: 0)
defmodule PetsTest do
  use ExUnit.Case
  import Phoenix.ConnTest
  LessTests.install(__MODULE__)
  @endpoint Endpoint
  for name <- ["cat", "dog", "cow"] do
    test "get #{name}", do: get(build_conn(), "/" <> unquote(name))
  end
end
"""


@pytest.mark.skipif(shutil.which("elixir") is None, reason="Elixir is not installed")
def test_a_picked_test_of_a_loop_runs_without_the_others(tmp_path: Path) -> None:
    library, script = tmp_path / "library.ex", tmp_path / "pets_test.exs"
    events, expected = tmp_path / "events", tmp_path / "expected"
    library.write_text(ENDPOINT.partition("defmodule Phoenix.ConnTest")[0] + CONN_TEST, "utf-8")
    script.write_text(LOOP, "utf-8")
    subprocess.run(["elixirc", str(library)], cwd=tmp_path, check=True)
    expected.write_text("pets_test.exs:9#PetsTest.test get dog", "utf-8")
    env = dict(os.environ, LESSTESTS_EVENTS=str(events), LESSTESTS_EXPECT=str(expected))
    command = ["elixir", "-pa", ".", "-r", str(HOOK), str(script)]
    done = subprocess.run(command, cwd=tmp_path, env=env, check=False, capture_output=True)
    suite = PhoenixTests.read(events, done.returncode, strict=True)
    assert suite.outcomes == {"pets_test.exs:9#PetsTest.test get dog": "passed"}
    assert [call.target for call in suite.calls] == ["/dog"]


def test_a_recording_without_requests_says_which_files_to_choose(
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
    assert "ConnTest verbs such as get and post" in error
    assert not (tmp_path / "run/suite.jsonl").exists()
