import json

import pytest

from lesstests.share import Share, Trace
from lesstests.share_compare import Observations
from lesstests.share_proxy import PrefixCache


def exchange(method, path, body=""):
    return {
        "request": {
            "method": method,
            "target": path,
            "headers": [["Content-Type", "application/json"]],
            "body": {"text": body},
        },
        "response": {"status": 200, "reason": "OK", "headers": [], "body": {"text": "{}"}},
    }


def record(name, calls, outcome="passed"):
    return {"test": name, "outcome": outcome, "errors": [], "exchanges": calls}


def test_json_origins_and_refill_barrier():
    def suite(rename, barrier=False):
        rows = [
            record(
                name,
                [
                    exchange("GET", "/createdb"),
                    exchange("POST", "/users", json.dumps({"name": name})),
                    exchange("GET", "/users"),
                ],
            )
            for name in ("red", "tan")
        ]
        return Share.plan([Trace.read(r, rename, barrier) for r in rows])

    assert suite(True)["planned_requests"] == 4
    assert suite(False)["planned_requests"] == 6
    assert suite(True, True)["planned_resets"] == 2


def test_last_request_is_never_setup_and_failed_test_stays_alone():
    rows = [record("a", [exchange("GET", "/")]), record("b", [exchange("GET", "/"), exchange("GET", "/")], "failed")]
    plan = Share.plan([Trace.read(r, True, False) for r in rows])
    assert plan["planned_requests"] == 3
    assert plan["alone"] == {"failed alone": 1, "no matching setup": 1}


def test_cache_requires_live_equality_and_is_scoped_to_tree():
    cache = PrefixCache()
    for request in ("x", "x", "y"):
        cache.begin_test([0])
        assert cache.answer(request, str.upper) == request.upper()
    assert (cache.forwarded, cache.hits, cache.mismatches) == (2, 1, 1)
    cache.begin_tree()
    cache.begin_test([0])
    assert cache.answer("x", str.lower) == "x"
    assert cache.forwarded == 3


def test_status_and_lost_assertions_survive_noise_mask():
    def observed(value, status, checks):
        r = record("a", [exchange("GET", "/")])
        r["checks"] = checks
        response = r["exchanges"][0]["response"]
        response["body"]["text"] = json.dumps({"random": value})
        response["status"] = status
        return r

    a, b = observed(1, 201, ["check"]), observed(2, 404, [])
    assert Observations.differences(a, a) == {"changed": [], "masked": []}
    delta = Observations.differences(a, b, observed(3, 201, []))
    assert set(delta["changed"]) == {(0, "status"), ("checks",)}
    assert delta["masked"] == [(0, "json", "random")]


def test_repair_moves_a_member_and_rechecks_the_whole_suite():
    from lesstests.share_replay import Repair

    baseline = {k: {**record(k, [exchange("GET", "/")]), "checks": ["a"]} for k in ("left", "right")}
    calls = []

    def run(trees):
        calls.append(len(trees))
        if len(trees) == 1:
            return {**baseline, "right": {**baseline["right"], "checks": []}}
        return baseline

    trees = [{"members": [{"test": k, "prefix_nodes": [0]} for k in baseline]}]
    final, moved, remaining = Repair.validate(trees, baseline, run, baseline.__getitem__)
    assert len(final) == 2
    assert moved == {"right": [("checks",)]}
    assert remaining == {}
    assert calls == [1, 2]


def test_redacted_prefix_has_its_own_singleton_reason():
    call = exchange("GET", "/")
    call["request"]["headers"].append(["Authorization", "<redacted>"])
    r = record("a", [call, exchange("GET", "/other")])
    assert Share.plan([Trace.read(r, True, False)])["alone"] == {"redacted header": 1}


def test_conflicting_writers_both_get_the_singleton_reason():
    calls = [exchange("GET", "/setup"), exchange("PUT", "/users")]
    traces = [Trace.read(record(k, calls), False, False) for k in ("a", "b")]
    assert Share.plan(traces)["alone"] == {"predicted conflict": 2}


def test_missing_control_answer_cannot_mask_an_observed_body_change():
    a = record("a", [exchange("GET", "/")])
    b = record("a", [exchange("GET", "/")])
    b["exchanges"][0]["response"]["body"] = {"text": "different"}
    delta = Observations.differences(a, b, record("a", []))
    assert delta["changed"]
    assert not delta["masked"]


def test_cache_restart_forgets_warmup_counts():
    cache = PrefixCache()
    cache.begin_tree()
    cache.begin_test([0])
    cache.answer("GET /", lambda request: "answer")
    cache.restart()
    assert (cache.forwarded, cache.hits, cache.live, cache.entries) == (0, 0, [], {})


def test_replay_on_a_started_service_resets_every_tree(tmp_path):
    from types import SimpleNamespace

    from lesstests.share_replay import Replay
    from lesstests.subject.java import Outcome

    events = []
    service = SimpleNamespace(
        reset=lambda: events.append("reset"), start=lambda: events.append("start"), stop=lambda: events.append("stop")
    )
    log = SimpleNamespace(take=lambda: ([], []))
    proxy = SimpleNamespace(cache=PrefixCache(), log=log)
    result = SimpleNamespace(outcome=Outcome("passed"), seconds=0.1, exit_code=0)
    runner = SimpleNamespace(run=lambda test: result)
    trees = [{"members": [{"test": "a.B.c", "prefix_nodes": []}]}, {"members": [{"test": "a.B.d", "prefix_nodes": []}]}]
    cost = Replay(service, proxy, runner, tmp_path / "checks.txt").replay(trees, tmp_path)
    assert events == ["reset", "reset"] and cost["resets"] == 2
    assert sorted(f.name for f in (tmp_path / "tests").iterdir()) == ["a.B.c.json", "a.B.d.json"]


def test_replay_refuses_a_missing_report_and_a_duplicate_member(tmp_path):
    from types import SimpleNamespace

    from lesstests.share_replay import Replay
    from lesstests.subject.java import Outcome

    service = SimpleNamespace(reset=lambda: None)
    proxy = SimpleNamespace(cache=PrefixCache(), log=SimpleNamespace(take=lambda: ([], [])))
    missing = SimpleNamespace(run=lambda test: SimpleNamespace(outcome=Outcome.ERROR, seconds=0.1, exit_code=0))
    tree = [{"members": [{"test": "a.B.c", "prefix_nodes": []}]}]
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    with pytest.raises(RuntimeError, match="report"):
        Replay(service, proxy, missing, tmp_path / "checks.txt").replay(tree, tmp_path / "one")
    passed = SimpleNamespace(run=lambda test: SimpleNamespace(outcome=Outcome.PASSED, seconds=0.1, exit_code=0))
    with pytest.raises(ValueError, match="more than once"):
        Replay(service, proxy, passed, tmp_path / "checks.txt").replay(tree + tree, tmp_path / "two")


def test_replay_redoes_a_skipped_singleton_at_once_like_record(tmp_path):
    from types import SimpleNamespace

    from lesstests.share_replay import Replay
    from lesstests.subject.java import Outcome

    events = []
    outcomes = {"a.B.c": [Outcome.SKIPPED, Outcome.SKIPPED, Outcome.PASSED], "a.B.d": [Outcome.PASSED]}

    def run(test):
        events.append(test.id)
        return SimpleNamespace(outcome=outcomes[test.id].pop(0), seconds=0.1, exit_code=0)

    service = SimpleNamespace(reset=lambda: events.append("reset"))
    proxy = SimpleNamespace(cache=PrefixCache(), log=SimpleNamespace(take=lambda: ([], [])))
    trees = [{"members": [{"test": "a.B.c", "prefix_nodes": []}]}, {"members": [{"test": "a.B.d", "prefix_nodes": []}]}]
    cost = Replay(service, proxy, SimpleNamespace(run=run), tmp_path / "checks.txt").replay(trees, tmp_path, 3)
    assert events == ["reset", "a.B.c", "reset", "a.B.c", "reset", "a.B.c", "reset", "a.B.d"]
    assert cost["redone"] == {"a.B.c": 2}
    assert cost["resets"] == 4 and cost["trees"] == 2
    assert json.loads((tmp_path / "tests" / "a.B.c.json").read_text())["outcome"] == "passed"
