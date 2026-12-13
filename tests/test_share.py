import json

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
    delta = Observations.differences(a, b, observed(3, 500, []))
    assert set(delta["changed"]) == {(0, "status"), ("checks",)}
    assert delta["masked"] == [(0, "json", "random")]
