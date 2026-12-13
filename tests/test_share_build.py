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
            for m in tree["members"]:
                shared = len(tree["members"]) > 1
                checks = [] if m["test"] == "x.Y.b" and shared else ["site"]
                record = {
                    "test": m["test"],
                    "outcome": "passed",
                    "errors": [],
                    "checks": checks,
                    "exchanges": [exchange("/createdb"), exchange("/" + m["test"])],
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
