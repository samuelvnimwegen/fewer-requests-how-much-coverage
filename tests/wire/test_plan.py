import pytest

from lesstests.wire.plan import Change, Edit, Extra, Place, WirePlan

EDIT = Edit(1, "GET /pet/{petId}", Change(Place("path", ("petId",)), 0))
EXTRA = Extra(0, "POST /user", (Change(Place("body", (0, "username")), ""),), "twin 1")


def test_a_plan_survives_json() -> None:
    plan = WirePlan((EDIT,), True, (EXTRA,))
    assert WirePlan.from_dict(plan.to_dict()) == plan
    assert plan.to_dict()["edits"] == [
        {"position": 1, "operation": "GET /pet/{petId}", "place": {"location": "path", "path": ["petId"]}, "value": 0}
    ]
    assert WirePlan.from_dict({}) == WirePlan()


def test_the_name_of_a_place_is_its_field() -> None:
    assert Place("query", ("status", 1)).name == "status"
    assert Place("path", ("petId",)).name == "petId"
    assert Place("body", ("tags", 0, "name")).name == "name"
    assert Place("body", ("users", 3)).name == "users"
    assert Place("body", (0,)).name == ""


def test_the_key_tells_plans_apart_but_not_two_plans_that_do_nothing() -> None:
    assert WirePlan().empty and not WirePlan((EDIT,)).empty and not WirePlan(extras=(EXTRA,)).empty
    assert WirePlan().key == WirePlan(translate_back=True).key
    assert WirePlan((EDIT,)).key != WirePlan((EDIT,), True).key
    assert WirePlan((EDIT,)).key == WirePlan.from_dict(WirePlan((EDIT,)).to_dict()).key
    assert len({WirePlan().key, WirePlan((EDIT,)).key, WirePlan(extras=(EXTRA,)).key}) == 3


def test_a_removal_survives_json_and_a_plain_change_keeps_its_old_form() -> None:
    removal = Change(Place("body", ("name",)), None, remove=True)
    assert Change.from_dict(removal.to_dict()) == removal
    assert "remove" not in Change(Place("body", ("name",)), 1).to_dict()


def test_an_edit_refuses_a_removal_also_from_a_saved_plan() -> None:
    removal = Change(Place("query", ("code", 0)), None, remove=True)
    with pytest.raises(ValueError, match="cannot remove"):
        Edit(0, "GET /zip", removal)
    with pytest.raises(ValueError, match="cannot remove"):
        Edit.from_dict({"position": 0, "operation": "GET /zip", **removal.to_dict()})
