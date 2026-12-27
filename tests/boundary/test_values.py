import random
from typing import Any

import pytest

from lesstests.api_traffic.parameter_constraints import Limits
from lesstests.boundary.values import Edge, Kind, ValueDomain


def _values(edges: list[Edge]) -> list[Any]:
    return [edge.value for edge in edges]


@pytest.mark.parametrize(
    ("sent", "text", "kind"),
    [
        (True, False, Kind.BOOLEAN),
        (7, False, Kind.INTEGER),
        ("7", True, Kind.INTEGER),
        ("-7", True, Kind.INTEGER),
        ("7", False, Kind.STRING),
        (1.5, False, Kind.NUMBER),
        ("1.5", True, Kind.NUMBER),
        ("doggie", True, Kind.STRING),
        (None, False, None),
    ],
)
def test_the_type_comes_from_the_sent_value_when_nothing_is_described(sent: Any, text: bool, kind: Kind | None) -> None:
    domain = ValueDomain.of(sent, None, text)
    assert (domain.kind if domain else None) == kind


def test_the_described_type_wins_over_the_sent_value() -> None:
    domain = ValueDomain.of("invalid_id", Limits("integer"), text=True)
    assert domain is not None and domain.kind is Kind.INTEGER
    assert _values(domain.edges()) == [0, 1]


@pytest.mark.parametrize(
    ("sent", "edges", "off_points"),
    [
        (5, [0, 1], [-1]),
        (2.5, [0, 1], [-1]),
        ("doggie", [""], ["a" * 1000]),
        (True, [False, True], []),
    ],
)
def test_a_value_without_limits_gets_the_fallback_list(sent: Any, edges: list[Any], off_points: list[Any]) -> None:
    domain = ValueDomain.of(sent, None)
    assert domain is not None
    assert domain.edges() == [Edge("fallback", value) for value in edges]
    assert domain.off_points() == [Edge("fallback", value) for value in off_points]


def test_a_lowest_and_highest_give_edges_and_off_points_on_both_sides() -> None:
    domain = ValueDomain(Kind.INTEGER, Limits("integer", lowest=1, highest=10), 5)
    assert domain.edges() == [Edge("lowest", 1), Edge("highest", 10)]
    assert domain.off_points() == [Edge("lowest", 0), Edge("highest", 11)]
    assert all(isinstance(value, int) for value in _values(domain.edges()))


def test_one_limit_alone_gives_one_edge_and_no_fallback() -> None:
    domain = ValueDomain(Kind.INTEGER, Limits("integer", lowest=1), 5)
    assert domain.edges() == [Edge("lowest", 1)]
    assert domain.off_points() == [Edge("lowest", 0)]


def test_lengths_cut_or_fill_the_sent_text() -> None:
    domain = ValueDomain(Kind.STRING, Limits("string", shortest=2, longest=8), "doggie")
    assert domain.edges() == [Edge("shortest", "do"), Edge("longest", "doggieaa")]
    assert domain.off_points() == [Edge("shortest", "d"), Edge("longest", "doggieaaa")]

    # Nothing is shorter than the empty text, so a shortest of 0 has no off point.
    empty = ValueDomain(Kind.STRING, Limits("string", shortest=0), "doggie")
    assert empty.edges() == [Edge("shortest", "")]
    assert empty.off_points() == []


def test_listed_values_are_the_edges_and_one_unlisted_value_is_the_off_point() -> None:
    texts = ValueDomain(Kind.STRING, Limits("string", listed=("available", "pending", "sold")), "sold")
    assert _values(texts.edges()) == ["available", "pending", "sold"]
    assert texts.off_points() == [Edge("listed", "availablex")]
    numbers = ValueDomain(Kind.INTEGER, Limits("integer", lowest=1, listed=(1, 2, 3)), 2)

    # The lowest is also a listed value, so it comes up once.
    assert numbers.edges() == [Edge("listed", 1), Edge("listed", 2), Edge("listed", 3)]
    assert numbers.off_points() == [Edge("listed", 4), Edge("lowest", 0)]


def test_random_values_stay_inside_the_limits_and_repeat_with_the_seed() -> None:
    order = ValueDomain(Kind.INTEGER, Limits("integer", lowest=1, highest=10), 5)
    status = ValueDomain(Kind.STRING, Limits("string", listed=("available", "sold")), "sold")
    name = ValueDomain(Kind.STRING, Limits("string", shortest=3, longest=5), "doggie")
    price = ValueDomain(Kind.NUMBER, Limits("number", lowest=0, highest=1), 0.5)
    rng = random.Random(7)
    for _ in range(200):
        assert 1 <= order.random(rng) <= 10
        assert status.random(rng) in ("available", "sold")
        assert 3 <= len(name.random(rng)) <= 5
        assert 0 <= price.random(rng) <= 1
    assert [order.random(random.Random(3)) for _ in range(2)] == [order.random(random.Random(3)) for _ in range(2)]


def test_random_values_without_limits_have_the_type_of_the_value() -> None:
    rng = random.Random(1)
    number = ValueDomain.of(5, None)
    text = ValueDomain.of("doggie", None)
    flag = ValueDomain.of(False, None)
    lower = ValueDomain(Kind.INTEGER, Limits("integer", lowest=2**40), 2**40)
    assert number is not None and text is not None and flag is not None
    for _ in range(100):
        assert isinstance(number.random(rng), int)
        assert 1 <= len(text.random(rng)) <= 20
        assert isinstance(flag.random(rng), bool)

        # A lowest above the default highest leaves one valid value.
        assert lower.random(rng) == 2**40


def test_a_random_number_without_limits_is_an_integer_of_32_bits() -> None:
    number = ValueDomain.of(2.5, None)
    described = ValueDomain.of("7", Limits("number"))
    assert number is not None and described is not None
    for seed in range(50):
        for domain in (number, described):
            drawn = domain.random(random.Random(seed))
            assert isinstance(drawn, int)
            assert -(2**31) <= drawn <= 2**31 - 1

    # One limit is enough to draw a number with decimals again.
    above = ValueDomain(Kind.NUMBER, Limits("number", lowest=0.5), 2.5)
    assert isinstance(above.random(random.Random(0)), float)


@pytest.mark.parametrize(
    ("schema", "sent", "expected"),
    [
        ({"type": "integer", "minimum": 1.5, "maximum": 4.9}, 3, [2, 4]),
        ({"type": "number", "exclusiveMinimum": 1.0, "maximum": 2}, 1.5, [1.0000000000000002, 2]),
        ({"type": "integer", "minimum": -6, "maximum": 6, "multipleOf": 2.5}, 3, [-5, 5]),
        ({"type": "number", "minimum": 0.11, "maximum": 0.39, "multipleOf": 0.1}, 0.22, [0.2, 0.3]),
        ({"type": "string", "enum": [None, "a", "xy"], "minLength": 2}, "a", ["xy"]),
        ({"type": "string", "minLength": 1, "maxLength": 2}, "🌿éa", ["🌿", "🌿é"]),
        ({"type": "integer", "minimum": 0, "enum": [True, 1, -1]}, 0, [1]),
        ({"type": "integer", "enum": [1.0, 1.5, 2.0, True]}, 3, [1, 2]),
        ({"type": "integer", "const": 3.0}, 4, [3]),
        ({"type": "number", "maximum": 1e-10, "minimum": 1e-10}, 1, [1e-10]),
    ],
)
def test_edges_respect_every_constraint(schema: dict[str, Any], sent: Any, expected: list[Any]) -> None:
    domain = ValueDomain.of(sent, Limits.of(schema))
    assert domain
    values = _values(domain.edges())
    assert values == expected and not any(isinstance(v, bool) for v in values)
    for seed in range(10):
        value = domain.random(random.Random(seed))
        assert domain.accepts(value)
    assert all(not domain.accepts(edge.value) for edge in domain.off_points())


def test_integer_edges_use_the_decimal_written_in_the_spec() -> None:
    domain = ValueDomain.of(7, Limits.of({"type": "integer", "exclusiveMinimum": 1e200}))
    assert domain
    assert domain.edges() == [Edge("lowest", 10**200 + 1)]
    assert domain.off_points() == [Edge("lowest", 10**200)]


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "format": "email"},
        {"type": "string", "pattern": "^a"},
        {"type": "string", "minLength": 10**30},
        {"type": "number", "minimum": 1, "exclusiveMaximum": 1},
        {"type": "number", "exclusiveMinimum": 1, "exclusiveMaximum": 1.0000000000000002},
        {"type": "integer", "multipleOf": 7, "minimum": 1, "maximum": 6},
        {"type": "integer", "enum": [True, False, None]},
        {"type": "string", "enum": [None]},
        {"type": "string", "oneOf": [{}, {}]},
    ],
)
def test_no_guess_for_unavailable_or_impossible_edges(schema: dict[str, Any]) -> None:
    domain = ValueDomain.of("a", Limits.of(schema))
    assert domain
    assert not domain.edges()
    assert domain.random(random.Random(3)) is None


def test_a_documented_unconstrained_value_has_no_invalid_off_point() -> None:
    for kind in Kind:
        assert not ValueDomain(kind, Limits(kind), 0).off_points()


@pytest.mark.parametrize("fmt", ["float", "double"])
def test_number_formats_keep_the_numeric_limits(fmt: str) -> None:
    domain = ValueDomain.of(5.5, Limits.of({"type": "number", "format": fmt, "minimum": 1.5, "maximum": 9}))
    assert domain and _values(domain.edges()) == [1.5, 9]
    assert 1.5 <= domain.random(random.Random(1)) <= 9


@pytest.mark.parametrize(("fmt", "length"), [("date", 10), ("date-time", 20)])
def test_date_probes_are_calendar_dates_and_respect_length(fmt: str, length: int) -> None:
    from datetime import datetime

    domain = ValueDomain.of("unused", Limits.of({"type": "string", "format": fmt}))
    assert domain and domain.edges()
    for value in [*_values(domain.edges()), domain.random(random.Random(1))]:
        assert len(value) == length and datetime.fromisoformat(value)
    short = ValueDomain.of("unused", Limits.of({"type": "string", "format": fmt, "maxLength": length - 1}))
    assert short and not short.edges() and short.random(random.Random(7)) is None
