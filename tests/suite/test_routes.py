import json

from lesstests.suite.layout import Call
from lesstests.suite.routes import RouteShapes


def _sent(target: str, body: object) -> Call:
    return Call("a", "POST", target, 200, json.dumps(body).encode())


def test_numbers_group_and_names_share_an_inner_child() -> None:
    """Requirement: Two collection names with the same inner child are one variable, and a number is an id."""
    calls = [Call("a", "GET", "/collections/one/points/5", 200), Call("a", "GET", "/collections/two/points/7", 404)]
    shapes = RouteShapes.learn(calls)
    assert shapes.operation(calls[0]) == "GET /collections/{name}/points/{id}"
    assert shapes.operation(calls[1]) == "GET /collections/{name}/points/{id}"


def test_a_segment_sent_as_a_value_is_a_name() -> None:
    """Requirement: A path segment that a body carried as a value names a thing."""
    calls = [_sent("/indexes", {"uid": "books"}), Call("a", "GET", "/indexes/books/settings", 200)]
    assert RouteShapes.learn(calls).operation(calls[1]) == "GET /indexes/{name}/settings"


def test_a_segment_sent_in_a_query_is_a_name() -> None:
    """Requirement: A query value counts as a seen value too."""
    calls = [Call("a", "GET", "/find?index=books", 200), Call("a", "GET", "/indexes/books", 200)]
    assert RouteShapes.learn(calls).operation(calls[1]) == "GET /indexes/{name}"


def test_a_value_under_three_parents_stays_a_word() -> None:
    """Requirement: A seen value that recurs under three raw parents is a word of the API."""
    calls = [_sent("/keys", {"actions": ["search"]})]
    calls += [Call("a", "POST", f"/indexes/{name}/search", 200) for name in ("one", "two", "three")]
    calls += [_sent("/indexes", {"uid": name}) for name in ("one", "two", "three")]
    assert RouteShapes.learn(calls).operation(calls[1]) == "POST /indexes/{name}/search"


def test_siblings_that_share_only_leaves_stay_words() -> None:
    """Requirement: A shared leaf proves nothing, so settings words are not folded into one variable."""
    calls = [Call("a", "GET", f"/indexes/x/settings/{word}", 200) for word in ("synonyms", "stop-words")]
    assert RouteShapes.learn(calls).operation(calls[0]) == "GET /indexes/x/settings/synonyms"


def test_two_collections_with_id_children_stay_two_operations() -> None:
    """Requirement: Sharing only an id as inner child does not fold two words of the API into one variable."""
    calls = [Call("a", "GET", path, 200) for path in ("/pets/1", "/owners/2", "/pets/1/tags", "/owners/2/pets")]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls[:2]] == ["GET /pets/{id}", "GET /owners/{id}"]


def test_a_variable_shapes_the_parents_below_it() -> None:
    """Requirement: Shapes are learned from the root down, so children of two names meet under one parent."""
    calls = [
        _sent("/indexes", {"uid": "books"}),
        _sent("/indexes", {"uid": "films"}),
        Call("a", "GET", "/indexes/books/docs/a/parts/1", 200),
        Call("a", "GET", "/indexes/films/docs/b/parts/2", 200),
    ]
    assert RouteShapes.learn(calls).operation(calls[2]) == "GET /indexes/{name}/docs/{name}/parts/{id}"


def test_no_traffic_gives_no_shapes() -> None:
    """Requirement: An empty recording learns nothing and still names an operation."""
    assert RouteShapes.learn([]).operation(Call("a", "GET", "/", 200)) == "GET /"


def test_an_encoded_slash_does_not_invent_an_extra_segment() -> None:
    calls = [Call("a", "GET", path, 200) for path in ("/files/a%2fb", "/files/a/b", "/files/a%252Fb")]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == ["GET /files/a%2Fb", "GET /files/a/b", "GET /files/a%252Fb"]


def test_a_seen_value_can_contain_an_encoded_slash() -> None:
    calls = [Call("a", "GET", "/files/a%2Fb?name=a%2Fb", 200)]
    assert RouteShapes.learn(calls).operation(calls[0]) == "GET /files/{name}"


def test_empty_path_segments_stay_in_the_operation() -> None:
    paths = ["/pets", "/pets/", "/pets//1", "//pets", "/"]
    calls = [Call("a", "GET", path, 200) for path in paths]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == [
        "GET /pets",
        "GET /pets/",
        "GET /pets//{id}",
        "GET //pets",
        "GET /",
    ]


def test_literal_markers_and_non_utf8_octets_are_distinct_values() -> None:
    paths = ["/pets/1", "/pets/%7Bid%7D", "/pets/%FF", "/pets/%FE"]
    calls = [Call("a", "GET", path, 200) for path in paths]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == [
        "GET /pets/{id}",
        "GET /pets/%7Bid%7D",
        "GET /pets/%FF",
        "GET /pets/%FE",
    ]


def test_a_name_below_different_numbered_parents_is_still_a_variable() -> None:
    calls = [Call("a", "GET", f"/orgs/{n}/members/alice?name=alice", 200) for n in (1, 2, 3)]
    assert RouteShapes.learn(calls).operation(calls[0]) == "GET /orgs/{id}/members/{name}"


def test_a_shared_version_does_not_merge_two_resources() -> None:
    paths = ["/users/v1", "/books/v1", "/users/v1/alice", "/books/v1/7"]
    calls = [Call("a", "GET", path, 200) for path in paths]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == [
        "GET /users/v1",
        "GET /books/v1",
        "GET /users/v1/alice",
        "GET /books/v1/{id}",
    ]


def test_version_and_prefix_words_are_not_ids_when_a_query_repeats_them() -> None:
    calls = [Call("a", "GET", f"/api/{version}/pets?area=api&version={version}", 200) for version in ("v1.0", "v2.0")]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == ["GET /api/v1.0/pets", "GET /api/v2.0/pets"]


def test_sibling_versions_with_the_same_inner_word_stay_distinct() -> None:
    calls = [Call("a", "GET", f"/api/{version}/pets/1", 200) for version in ("v1", "v2", "v2beta1")]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == [
        "GET /api/v1/pets/{id}",
        "GET /api/v2/pets/{id}",
        "GET /api/v2beta1/pets/{id}",
    ]


def test_created_collections_with_separate_items_can_share_a_lookup_route() -> None:
    calls = [
        Call("a", "POST", "/teams/4/books", 201),
        Call("a", "GET", "/teams/4/books/17", 200),
        Call("a", "GET", "/teams/4/books/slug/novel", 200),
        Call("b", "POST", "/teams/4/authors", 201),
        Call("b", "GET", "/teams/4/authors/ec38df32-ceda-4cfa-9b4a-1aeb94ad551a", 404),
        Call("b", "GET", "/teams/4/authors/slug/bob", 200),
    ]
    shapes = RouteShapes.learn(calls)
    assert [shapes.operation(call) for call in calls] == [
        "POST /teams/{id}/books",
        "GET /teams/{id}/books/{id}",
        "GET /teams/{id}/books/slug/novel",
        "POST /teams/{id}/authors",
        "GET /teams/{id}/authors/{uuid}",
        "GET /teams/{id}/authors/slug/bob",
    ]


def test_creating_items_below_a_variable_keeps_the_variable() -> None:
    calls = [
        Call("a", "POST", "/projects/a/issues", 201),
        Call("a", "GET", "/projects/a/issues/1", 200),
        Call("b", "POST", "/projects/b/issues", 201),
        Call("b", "GET", "/projects/b/issues/2", 200),
    ]
    shapes = RouteShapes.learn(calls)
    assert {shapes.operation(call) for call in calls} == {
        "POST /projects/{name}/issues",
        "GET /projects/{name}/issues/{id}",
    }


def test_a_named_resource_or_an_unsuccessful_creation_still_groups() -> None:
    calls = [
        Call("a", "POST", "/projects/red?name=red", 201),
        Call("a", "GET", "/projects/red/1", 200),
        Call("a", "GET", "/projects/red/issues/1", 200),
        Call("b", "POST", "/projects/blue", 409),
        Call("b", "GET", "/projects/blue/2", 200),
        Call("b", "GET", "/projects/blue/issues/2", 200),
    ]
    shapes = RouteShapes.learn(calls)
    assert shapes.operation(calls[0]) == shapes.operation(calls[3]) == "POST /projects/{name}"


def test_a_word_seen_under_three_parents_can_still_be_a_created_collection() -> None:
    """Requirement: A sighting that does not make a word a name does not remove its creation protection either."""
    calls = [_sent("/words", {"names": ["one", "two", "three"], "kinds": ["issues", "pulls"]})]
    for name in ("one", "two", "three"):
        for kind in ("issues", "pulls"):
            calls += [
                Call("a", "POST", f"/projects/{name}/{kind}", 201),
                Call("a", "GET", f"/projects/{name}/{kind}/5", 200),
                Call("a", "GET", f"/projects/{name}/{kind}/search/open", 200),
            ]
    shapes = RouteShapes.learn(calls)
    assert {shapes.operation(call) for call in calls[1:]} == {
        f"{method} /projects/{{name}}/{kind}{rest}"
        for kind in ("issues", "pulls")
        for method, rest in (("POST", ""), ("GET", "/{id}"), ("GET", "/search/open"))
    }


def test_branches_with_more_private_than_shared_words_stay_separate() -> None:
    calls = [
        Call("t", "GET", f"/{root}/{group}/1", 422, answer_body=b'["books","authors"]')
        for root, groups in [("books", ("id", "title", "genre")), ("authors", ("id", "name", "city"))]
        for group in groups
    ]
    shapes = RouteShapes.learn(calls)
    assert shapes.operation(calls[0]) == "GET /books/id/{id}"
    assert shapes.operation(calls[3]) == "GET /authors/id/{id}"


def test_two_private_words_do_not_beat_two_shared_words() -> None:
    calls = [
        Call("t", "GET", f"/{tenant}/{group}/1", 200)
        for tenant, groups in [("one", ("a", "b", "c", "d")), ("two", ("a", "b"))]
        for group in groups
    ]
    shapes = RouteShapes.learn(calls)
    assert shapes.operation(calls[0]) == shapes.operation(calls[4]) == "GET /{name}/a/{id}"


def test_a_query_value_does_not_hide_a_branch_with_two_unique_inner_words() -> None:
    calls = [
        Call("t", "GET", "/v1/books/by-title/alpha?list=books", 200),
        Call("t", "GET", "/v1/books/by-author/beta", 200),
    ]
    assert RouteShapes.learn(calls).operation(calls[0]) == "GET /v1/books/by-title/alpha"


def test_repeated_paths_below_one_word_do_not_count_as_two_branches() -> None:
    calls = [
        Call("t", "GET", "/teams/blue/users/1?team=blue", 200),
        Call("t", "GET", "/teams/blue/users/2", 200),
        Call("t", "GET", "/teams/blue/summary", 200),
    ]
    assert RouteShapes.learn(calls).operation(calls[0]) == "GET /teams/{name}/users/{id}"


def test_a_three_character_name_inside_an_array_can_identify_a_resource() -> None:
    create = _sent("/users", {"members": [{"name": "amy"}]})
    read = Call("a", "GET", "/users/amy", 200)
    shapes = RouteShapes.learn([create, read])
    assert shapes.operation(read) == "GET /users/{name}"
    assert shapes.shaped(["users", "amy"]) == ["users", "{name}"]


def test_a_value_below_two_words_does_not_join_them() -> None:
    """Requirement: a shared group name does not hide that two resources are different operations."""
    calls = [
        Call("a", "DELETE", "/jobs/DEFAULT/daily", 204),
        Call("b", "DELETE", "/triggers/DEFAULT/daily", 204),
        Call("c", "GET", "/jobs", 200, answer_body=b'[{"group": "DEFAULT", "name": "daily"}]'),
    ]
    shapes = RouteShapes.learn(calls)
    assert len({shapes.operation(call) for call in calls}) == 3


def test_a_shared_word_beside_a_value_still_joins_two_names() -> None:
    calls = [
        Call("a", "GET", "/collections/a/points/scroll", 200),
        Call("a", "GET", "/collections/a/DEFAULT/scroll", 200),
        Call("b", "GET", "/collections/b/points/scroll", 200),
        Call("b", "GET", "/collections/b/DEFAULT/scroll", 200, answer_body=b'{"group": "DEFAULT"}'),
    ]
    shapes = RouteShapes.learn(calls)
    assert shapes.operation(calls[0]) == shapes.operation(calls[2]) == "GET /collections/{name}/points/scroll"
