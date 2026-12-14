import json

from lesstests.share_build import Build


def exchange(path):
    return {
        "request": {"method": "GET", "target": path, "headers": [], "body": {"text": ""}},
        "response": {"status": 200, "reason": "OK", "headers": [], "body": {"text": "{}"}},
    }


class FakeReplay:
    """Every test refills, then reads its own path. Test b loses its check when it shares a tree."""

    def __init__(self):
        self.calls = []

    def replay(self, trees, out):
        self.calls.append([[m["test"] for m in t["members"]] for t in trees])
        (out / "tests").mkdir()
        for tree in trees:
            for position, m in enumerate(tree["members"]):
                shared = len(tree["members"]) > 1
                checks = [] if m["test"] == "x.Y.b" and shared else ["site"]
                record = {
                    "test": m["test"],
                    "outcome": "passed",
                    "errors": [],
                    "checks": checks,
                    "exchanges": [exchange("/createdb"), exchange("/" + m["test"])],
                    "forwarded_exchanges": [exchange("/createdb")] * (position == 0) + [exchange("/" + m["test"])],
                }
                (out / "tests" / (m["test"] + ".json")).write_text(json.dumps(record))
        return {"resets": len(trees)}


def test_build_replays_the_whole_forest_until_it_holds(tmp_path):
    replay = FakeReplay()
    result = Build(replay, tmp_path).run(["x.Y.a", "x.Y.b", "x.Y.c"])
    assert result["moved"] == ["x.Y.b"]
    assert result["rounds"] == 2
    assert [len(t["members"]) for t in result["trees"]] == [2, 1]
    assert replay.calls[0] == [["x.Y.a"], ["x.Y.b"], ["x.Y.c"]]
    assert sorted(sum(replay.calls[-1], [])) == ["x.Y.a", "x.Y.b", "x.Y.c"]
    assert (tmp_path / "forest.json").exists()
    assert result["accepted_round"]["cached_calls"] == {"GET /createdb": 1}
    assert result["accepted_round"]["name"] == "round2"


class SkippingReplay(FakeReplay):
    """Test c is skipped twice alone. The replay redoes it at once, as Record does, and reports the redo."""

    def __init__(self):
        super().__init__()
        self.redo = []

    def replay(self, trees, out, redo_skipped=0):
        self.redo.append(redo_skipped)
        cost = super().replay(trees, out)
        if redo_skipped and all(len(t["members"]) == 1 for t in trees):
            cost["redone"] = {"x.Y.c": 2}
        return cost


def test_build_redoes_a_skipped_test_like_record(tmp_path):
    replay = SkippingReplay()
    result = Build(replay, tmp_path, redo_skipped=3).run(["x.Y.a", "x.Y.b", "x.Y.c"])
    assert result["redone"] == {"x.Y.c": 2}
    assert replay.redo[0] == 3 and set(replay.redo[1:]) <= {0}
    assert not list(tmp_path.glob("redo*"))
    assert sorted(sum(([m["test"] for m in t["members"]] for t in result["trees"]), [])) == ["x.Y.a", "x.Y.b", "x.Y.c"]


def test_build_without_redo_keeps_the_skip(tmp_path):
    result = Build(SkippingReplay(), tmp_path).run(["x.Y.a", "x.Y.b", "x.Y.c"])
    assert result["redone"] == {}
