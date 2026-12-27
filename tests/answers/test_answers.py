import dataclasses
import gzip
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest

from lesstests.answers import AnswerReport
from lesstests.api_traffic.request_response import Body, Exchange, Headers, HttpRequest, HttpResponse
from lesstests.cli import main
from lesstests.record.recorded_test import RecordedTest
from lesstests.record.recording_storage import Recording
from lesstests.subject.java import JavaTest, Outcome


def exchange(
    value: Any, target: str = "/items", status: int = 200, encoding: str = "", request: bytes = b""
) -> Exchange:
    raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
    headers = Headers((("Content-Encoding", encoding),)) if encoding else Headers()
    return Exchange(HttpRequest("POST", target, Headers(), Body(request)), HttpResponse(status, "", headers, Body(raw)))


def save(path: Path, tests: dict[str, list[Exchange]], suite: str = "suite") -> Path:
    recording = Recording(path)
    recording.write_meta({"suite": suite, "subject": "service"})
    for name, exchanges in tests.items():
        recording.save(RecordedTest(JavaTest("suite.Api", name), Outcome.PASSED, 1, exchanges))
    return path


def test_stability_uses_all_references_and_tests_of_each_shape(tmp_path: Path) -> None:
    def data(clock: int, state: int, other_route: int) -> dict[str, list[Exchange]]:
        return {
            "a": [exchange({"time": clock, "x": 1}, "/items?tag=one")],
            "b": [exchange({"time": state, "x": 1}, "/items?tag=two")],
            "c": [exchange({"time": other_route}, "/other?tag=two")],
        }

    refs = [save(tmp_path / str(i), data(i // 2, 1, 1)) for i in range(3)]
    run = save(tmp_path / "run", data(9, 9, 9))
    report = AnswerReport.compare(refs, run)
    assert list(report.changes) == ["suite.Api.c"]
    change = report.changes["suite.Api.c"][0]
    assert (change.path, change.reference, change.new) == ('$["time"]', "1", "9")


def test_case_alignment_keeps_inputs_occurrences_and_issued_ids(tmp_path: Path) -> None:
    def sequence(issued: int, changed: bool) -> dict[str, list[Exchange]]:
        a = exchange("a", f"/items/{issued}", request=b'{"n":1}')
        b = exchange("b", f"/items/{issued}", request=b'{"n":2}')
        end = exchange(
            "z" if changed else "a", f"/items/{issued}", status=201 if changed else 200, request=b'{"n":1.0}'
        )
        return {"a": [exchange({"id": issued}), *([b, a] if changed else [a, b]), end]}

    refs = [save(tmp_path / str(i), sequence(i, False)) for i in (4, 5)]
    report = AnswerReport.compare(refs, save(tmp_path / "run", sequence(8, True)))
    assert report.compared_keys == 4
    rows = report.changes["suite.Api.a"]
    assert [(r.location.occurrence, r.path, r.reference, r.new) for r in rows] == [
        (1, "$", '"a"', '"z"'),
        (1, "status", "200", "201"),
    ]


def test_empty_text_gzip_binary_unicode_and_large_bodies(tmp_path: Path) -> None:
    before = [b"", b"not JSON", b"\xff", {"é": "a" * 800_000}]
    after = [b" ", b"not json", b"\xfe", {"é": "a" * 799_999 + "b"}]
    original = {"a": [exchange(v) for v in before]}
    refs = [save(tmp_path / str(i), original) for i in range(2)]
    run = save(
        tmp_path / "run",
        {
            "a": [
                exchange(gzip.compress(v if isinstance(v, bytes) else json.dumps(v).encode()), encoding="gzip")
                for v in after
            ]
        },
    )
    rows = AnswerReport.compare(refs, run).changes["suite.Api.a"]
    assert [(r.location.occurrence, r.path) for r in rows] == [
        (0, "text"),
        (1, "text"),
        (2, "base64"),
        (3, '$["\\u00e9"]'),
    ]
    assert rows[-1].new == '"' + "a" * 799_999 + 'b"'


def test_lists_ignore_order_keep_duplicates_and_preserve_object_associations(tmp_path: Path) -> None:
    a, b = {"k": "x", "v": [1, 2]}, {"k": "y", "v": [4]}
    body = [a, a, b]
    refs = [save(tmp_path / "a", {"a": [exchange(body)]}), save(tmp_path / "b", {"a": [exchange([b, a, a])]})]
    for i, (new, changed) in enumerate(
        [
            ([b, {**a, "v": [2, 1]}, a], False),
            ([a, b], True),
            ([{**b, "v": a["v"]}, {**a, "v": b["v"]}, a], True),
        ]
    ):
        report = AnswerReport.compare(refs, save(tmp_path / f"run{i}", {"a": [exchange(new)]}))
        assert bool(report.changes) is changed


def test_missing_leaf_is_distinct_from_null_and_new_fields_are_ignored(tmp_path: Path) -> None:
    refs = [save(tmp_path / str(i), {"a": [exchange({"x": None, "truth": True, "empty": []})]}) for i in range(2)]
    report = AnswerReport.compare(refs, save(tmp_path / "run", {"a": [exchange({"truth": 1, "new": 42, "empty": {}})]}))
    assert [(r.reference, r.new) for r in report.changes["suite.Api.a"]] == [
        ("[]", "{}"),
        ("true", "1"),
        ("null", None),
    ]


def test_cli_counts_missing_calls_and_omitted_tests(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    refs = [save(tmp_path / str(i), {"a": [exchange(1)], "b": [exchange(2)]}) for i in range(2)]
    run = save(tmp_path / "run", {"a": [exchange(2, "/other")]})
    args = ["answers", "--reference", *map(str, refs), "--run", str(run)]
    with pytest.raises(SystemExit) as ex:
        main([*args, "--format", "json"])
    assert ex.value.code == 1
    data = json.loads(capsys.readouterr().out)
    assert data["counts"] == {"suite.Api.a": 1}
    assert data["changes"]["suite.Api.a"][0]["path"] == "exchange"
    assert data["changed_leaves_or_keys"] == data["changed_tests"] == data["unmatched_run_keys"] == 1
    assert data["omitted_tests"] == ["suite.Api.b"]
    save(run, {"a": [exchange(1)]})
    main(args)
    assert (
        capsys.readouterr().out.strip() == "Changed tests: 0, differences: 0, matched exchanges: 1, omitted tests: 1, "
        "unjudged reference exchanges: 0, unmatched run exchanges: 0"
    )


def test_invalid_inputs_exit_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    a, b = [save(tmp_path / name, {"a": []}) for name in ("a", "b")]
    c = save(tmp_path / "c", {"c": []})
    d = save(tmp_path / "d", {"a": []}, "other")
    for refs, run, error in [
        ([a], b, "two distinct"),
        ([a, a], b, "two distinct"),
        ([a, d], b, "different suites"),
        ([a, b], d, "different suites"),
        ([a, c], b, "different test sets"),
        ([a, b], c, "absent from references"),
        ([a, b], tmp_path / "missing", "Cannot compare recordings"),
    ]:
        with pytest.raises(SystemExit) as ex:
            main(["answers", "--reference", *map(str, refs), "--run", str(run)])
        assert ex.value.code == 2
        assert error in capsys.readouterr().err


@pytest.mark.parametrize("match", ["literal", "shape"])
def test_selected_run_and_changed_file_times_are_independent(tmp_path: Path, match: str) -> None:
    records = {"a": [exchange({"id": 7})], "b": [exchange("same", "/items/7")]}
    refs = [save(tmp_path / str(i), records) for i in range(2)]
    run = save(tmp_path / "run", records)
    for i, folder in enumerate([*refs, run]):
        stamp = 100 if i == 2 else 1
        os.utime(folder / "tests/suite.Api.a.json", (stamp, stamp))
        os.utime(folder / "tests/suite.Api.b.json", (50, 50))
    report = AnswerReport.compare(refs, run, match)
    assert report.compared_keys == 2
    assert not report.changes
    selected = save(tmp_path / "selected", {"b": records["b"]})
    report = AnswerReport.compare(refs, selected, match)
    assert (report.compared_keys, report.omitted_tests) == (1, ["suite.Api.a"])
    assert not report.changes
    assert not report.extra_run_exchanges


def test_random_inputs_name_all_unjudged_exchanges_including_later_references(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def data(tag: str, kind: str) -> dict[str, list[Exchange]]:
        return {"a": [exchange(kind, f"/items?tag={tag}"), exchange("ok", "/other")]}

    refs = [save(tmp_path / str(i), data(f"private-ref-{i}", "dog")) for i in range(3)]
    run = save(tmp_path / "run", data("private-run", "cat"))
    args = ["answers", "--reference", *map(str, refs), "--run", str(run)]
    main(args)
    lines = capsys.readouterr().out
    for i in range(1, 4):
        assert f"suite.Api.a: unjudged reference {i} exchange 1 " in lines
    assert "private" not in lines
    main([*args, "--format", "json"])
    raw = capsys.readouterr().out
    assert "private" not in raw
    report = json.loads(raw)
    assert report["match"] == "literal" and report["compared_keys"] == 1
    assert [(r["reference_number"], r["exchange"]) for r in report["unjudged_references"]["suite.Api.a"]] == [
        (1, 1),
        (2, 1),
        (3, 1),
    ]
    assert [r["exchange"] for r in report["extra_run_exchanges"]["suite.Api.a"]] == [1]
    with pytest.raises(SystemExit) as ex:
        main([*args, "--match", "shape", "--format", "json"])
    assert ex.value.code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["compared_keys"] == 2 and not report["unjudged_references"]
    assert [(c["reference"], c["new"]) for c in report["changes"]["suite.Api.a"]] == [('"dog"', '"cat"')]


def test_shape_uses_repeat_count_for_different_request_values(tmp_path: Path) -> None:
    def calls(a: str, b: str, second: int) -> dict[str, list[Exchange]]:
        return {"a": [exchange(1, f"/search?q={a}"), exchange(second, f"/search?q={b}")]}

    refs = [save(tmp_path / str(i), calls(f"a{i}", f"b{i}", 2)) for i in range(2)]
    report = AnswerReport.compare(refs, save(tmp_path / "run", calls("x", "y", 3)), "shape")
    assert report.compared_keys == 2
    assert [
        (c.location.occurrence, c.location.exchange, c.reference, c.new) for c in report.changes["suite.Api.a"]
    ] == [(1, 2, "2", "3")]


@pytest.mark.parametrize("match", ["literal", "shape"])
@pytest.mark.parametrize("cross", [False, True])
def test_moving_first_key_in_a_list_preserves_the_stable_name(tmp_path: Path, cross: bool, match: str) -> None:
    def items(x: str, y: str, name: str) -> dict[str, list[Exchange]]:
        return {"a": [exchange([{"clock": x, "id": 1, "name": name}, {"clock": y, "id": 2, "name": "b"}])]}

    refs = [
        save(tmp_path / "r1", items("1", "2", "a")),
        save(tmp_path / "r2", items("2" if cross else "4", "1" if cross else "3", "a")),
    ]
    for ref in refs:
        assert not AnswerReport.compare(refs, ref, match).changes
    run = save(tmp_path / "run", items("1", "2", "a"))
    assert not AnswerReport.compare(refs, run, match).changes
    save(run, items("1", "2", "z"))
    rows = AnswerReport.compare(refs, run, match).changes["suite.Api.a"]
    assert [(c.reference, c.new) for c in rows if c.path.endswith('["name"]')] == [('"a"', '"z"')]


def test_damaged_gzip_magic_without_header_and_deep_json(tmp_path: Path) -> None:
    def nested(value: int) -> bytes:
        return b"[" * 900 + str(value).encode() + b"]" * 900

    broken = gzip.compress(b'{"n":1}')[:10]
    refs = [
        save(tmp_path / str(i), {"a": [exchange(broken), exchange(nested(1)), exchange(gzip.compress(b"1"))]})
        for i in range(2)
    ]
    run = save(tmp_path / "run", {"a": [exchange(broken + b"x"), exchange(nested(2)), exchange(gzip.compress(b"2"))]})
    changes = AnswerReport.compare(refs, run).changes["suite.Api.a"]
    leaves = [(c.location.exchange, c.path) for c in changes if not c.path.endswith("#item")]
    assert leaves == [(1, "base64"), (2, "$" + "[*]" * 900), (3, "$")]
    item_paths = {c.path for c in changes if c.path.endswith("#item")}
    assert item_paths == {"$" + "[*]" * depth + "#item" for depth in range(1, 901)}


def test_agreed_route_and_extra_locations_hide_request_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = exchange(0, "/items/private-path?command=private-command&q=private-path", request=b'{"n":"private-body"}')
    req = dataclasses.replace(sample.request, headers=Headers((("Authorization", "private-credential"),)))
    sample = dataclasses.replace(sample, request=req)
    refs = [save(tmp_path / str(i), {"a": [sample]}) for i in range(2)]
    run = save(tmp_path / "run", {"a": [sample, sample]})
    args = ["answers", "--reference", *map(str, refs), "--run", str(run)]
    main([*args, "--format", "json"])
    raw = capsys.readouterr().out
    assert "private-" not in raw
    rows = json.loads(raw)["extra_run_exchanges"]["suite.Api.a"]
    assert [(r["route"], r["exchange"], r["occurrence"]) for r in rows] == [("POST /items/{segment}", 2, 1)]
    main(args)
    raw = capsys.readouterr().out
    assert "private-" not in raw
    assert "suite.Api.a: unmatched run exchange 2 (POST /items/{segment})" in raw


def test_cli_crash_keeps_the_traceback_and_exits_four(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    refs = [save(tmp_path / str(i), {"a": [exchange(1)]}) for i in range(2)]

    def bug(*args: object) -> None:
        raise TypeError("internal failure")

    monkeypatch.setattr(AnswerReport, "compare", bug)
    with pytest.raises(SystemExit) as ex:
        main(["answers", "--reference", *map(str, refs), "--run", str(refs[0])])
    assert ex.value.code == 4
    assert "TypeError: internal failure" in capsys.readouterr().err


def test_comparison_ignores_spec_and_rejects_bad_recording_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    refs = [save(tmp_path / str(i), {"a": [exchange(1)]}) for i in range(2)]
    run = save(tmp_path / "run", {"a": [exchange(1)]})
    bad = tmp_path / "spec.json"
    bad.write_text("invalid json")
    Recording(run).write_meta({"subject": "service", "suite": "suite", "spec": str(bad)})
    args = ["answers", "--reference", *map(str, refs), "--run", str(run)]
    main(args)
    assert "matched exchanges: 1" in capsys.readouterr().out
    (run / "tests" / "suite.Api.a.json").write_text("{}")
    with pytest.raises(SystemExit) as ex:
        main(args)
    assert ex.value.code == 2
    assert "Cannot read recording" in capsys.readouterr().err


def test_changed_response_reports_redact_echoed_request_values_and_credentials(tmp_path: Path) -> None:
    def data(new: bool) -> dict[str, list[Exchange]]:
        tag = "hidden-lookup"
        auth = "hidden-credential"
        payload = {
            "echo": tag if new else "before",
            "message": f"denied {auth}" if new else "ok",
            "accessToken": "hidden-new" if new else "hidden-old",
        }
        ex = exchange(payload, f"/items?q={tag}")
        req = dataclasses.replace(ex.request, headers=Headers((("Authorization", f"Bearer {auth}"),)))
        return {"a": [dataclasses.replace(ex, request=req)]}

    refs = [save(tmp_path / str(i), data(False)) for i in range(2)]
    report = AnswerReport.compare(refs, save(tmp_path / "run", data(True)))
    raw = json.dumps(report.json())
    assert "hidden-" not in raw
    assert len(report.changes["suite.Api.a"]) == 3
    assert all(c.new == "<redacted>" for c in report.changes["suite.Api.a"])


@pytest.mark.parametrize("match", ["literal", "shape"])
def test_reference_lengths_preserve_minimum_item_counts(tmp_path: Path, match: str) -> None:
    def items(*names: str) -> dict[str, list[Exchange]]:
        return {"a": [exchange({"items": [{"name": n} for n in names]})]}

    refs = [save(tmp_path / "r1", items("b", "c")), save(tmp_path / "r2", items("a", "b", "c"))]
    for path in refs:
        assert not AnswerReport.compare(refs, path, match).changes
    run = save(tmp_path / "run", items("z", "c"))
    rows = AnswerReport.compare(refs, run, match).changes["suite.Api.a"]
    expected = [
        ('$["<redacted>"][*]["name"]', '"b"', '"z"'),
        ('$["<redacted>"][*]#item', '{"name":"b"}', '{"name":"z"}'),
    ]
    assert [(c.path, c.reference, c.new) for c in rows] == expected

    refs = [save(tmp_path / "r1", items("b", "b", "c")), save(tmp_path / "r2", items("a", "b", "b", "c"))]
    save(run, items("c", "b", "z"))
    rows = AnswerReport.compare(refs, run, match).changes["suite.Api.a"]
    assert [(c.path, c.reference, c.new) for c in rows] == expected


@pytest.mark.parametrize("changed", ["t1", "t2"])
@pytest.mark.parametrize("match", ["literal", "shape"])
def test_list_mask_in_one_test_preserves_shared_counts_in_each_test(tmp_path: Path, changed: str, match: str) -> None:
    def items(x: int, y: int) -> list[Exchange]:
        return [exchange({"items": [{"k": "a", "v": x}, {"k": "b", "v": y}]})]

    ordinary = {"t1": items(1, 2), "t2": items(1, 2)}
    refs = [save(tmp_path / "r1", ordinary), save(tmp_path / "r2", {**ordinary, "t1": items(2, 1)})]
    run = save(tmp_path / "run", {**ordinary, changed: items(1, 1)})
    rows = AnswerReport.compare(refs, run, match).changes
    assert list(rows) == [f"suite.Api.{changed}"]
    expected = [('$["<redacted>"][*]["v"]', "2", "1")]
    if changed == "t2":
        expected.append(('$["<redacted>"][*]#item', '{"k":"b","v":2}', '{"k":"b","v":1}'))
    assert [(c.path, c.reference, c.new) for c in rows[f"suite.Api.{changed}"]] == expected
    for ref in refs:
        assert not AnswerReport.compare(refs, ref, match).changes


@pytest.mark.parametrize("tag", ["abcd", "café", 'a"b\\c', "abcd1234"])
def test_request_literal_inside_a_response_is_redacted(tmp_path: Path, tag: str) -> None:
    target = "/pets?" + urlencode({"session": tag})

    def page(number: int) -> dict[str, list[Exchange]]:
        return {"a": [exchange({"next": f"/next?session={tag}&page={number}"}, target)]}

    refs = [save(tmp_path / str(i), page(2)) for i in range(2)]
    (row,) = AnswerReport.compare(refs, save(tmp_path / "run", page(3))).changes["suite.Api.a"]
    assert (row.reference, row.new) == ("<redacted>", "<redacted>")


def test_partial_token_and_one_sided_redaction(tmp_path: Path) -> None:
    def data(text: str, phrase: str) -> dict[str, list[Exchange]]:
        ex = exchange({"text": text, "phrase": phrase}, "/hello")
        request = dataclasses.replace(ex.request, headers=Headers((("Authorization", "Bearer prefix.payload.sig"),)))
        return {"a": [dataclasses.replace(ex, request=request)]}

    refs = [save(tmp_path / str(i), data("sig", "hello")) for i in range(2)]
    run = save(tmp_path / "run", data("payload", "goodbye"))
    rows = AnswerReport.compare(refs, run).changes["suite.Api.a"]
    assert [(r.path, r.reference, r.new) for r in rows] == [
        ('$["phrase"]', "<redacted>", '"goodbye"'),
        ('$["text"]', "<redacted>", "<redacted>"),
    ]


def test_unjudged_exit_policy_and_precedence(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    refs = [save(tmp_path / str(i), {"a": [exchange("ok", f"/pets?v={i}")]}) for i in range(2)]
    run = save(tmp_path / "run", {"a": [exchange("ok", "/pets?v=run")]})
    args = ["answers", "--reference", *map(str, refs), "--run", str(run)]
    assert main(args) is None
    assert "matched exchanges: 0" in capsys.readouterr().out
    with pytest.raises(SystemExit) as ex:
        main([*args, "--fail-on-unjudged"])
    assert ex.value.code == 3
    assert main([*args, "--match", "shape", "--fail-on-unjudged"]) is None
    save(run, {"a": [exchange("different", "/pets?v=run"), exchange("extra", "/other")]})
    with pytest.raises(SystemExit) as ex:
        main([*args, "--match", "shape", "--fail-on-unjudged"])
    assert ex.value.code == 1
    save(run, {"a": [exchange("ok", "/pets?v=run"), exchange("extra", "/other")]})
    with pytest.raises(SystemExit) as ex:
        main([*args, "--match", "shape", "--fail-on-unjudged"])
    assert ex.value.code == 3


def test_shape_pairs_reordered_inputs_by_occurrence(tmp_path: Path) -> None:
    a, b = exchange("left", "/search?q=a"), exchange("right", "/search?q=b")
    refs = [save(tmp_path / str(i), {"a": [a, b]}) for i in range(2)]
    run = save(tmp_path / "run", {"a": [b, a]})
    assert not AnswerReport.compare(refs, run).changes
    changes = AnswerReport.compare(refs, run, "shape").changes["suite.Api.a"]
    assert [(r.location.occurrence, r.reference, r.new) for r in changes] == [
        (0, '"left"', '"right"'),
        (1, '"right"', '"left"'),
    ]


def test_routes_require_reference_agreement(tmp_path: Path) -> None:
    refs = [save(tmp_path / str(i), {"a": [exchange(1, f"/items/private{i}")]}) for i in range(2)]
    run = save(tmp_path / "run", {"a": [exchange(2, "/items/privateRun")]})
    report = AnswerReport.compare(refs, run)
    assert {r.route for r in report.unjudged_references["suite.Api.a"]} == {"POST /items/{segment}"}
    assert [r.route for r in report.extra_run_exchanges["suite.Api.a"]] == ["POST /items/{segment}"]


@pytest.mark.parametrize("error", [AttributeError("bug"), TypeError("bug"), KeyError("bug"), ValueError("bug")])
def test_internal_recording_errors_propagate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    refs = [save(tmp_path / str(i), {"a": []}) for i in range(2)]

    def bug(*args: object) -> None:
        raise error

    monkeypatch.setattr(Recording, "meta", bug)
    with pytest.raises(type(error), match="bug"):
        AnswerReport.compare(refs, refs[0])


def test_optional_items_may_shift_every_common_item(tmp_path: Path) -> None:
    def data(names: list[str]) -> dict[str, list[Exchange]]:
        return {"a": [exchange({"items": names})]}

    refs = [save(tmp_path / str(i), data(names)) for i, names in enumerate([["b", "c"], ["b", "c", "z"]])]
    run = save(tmp_path / "run", data(["0", "a", "b", "c"]))
    assert not AnswerReport.compare(refs, run).changes


def test_a_wholly_volatile_list_field_still_masks_other_tests(tmp_path: Path) -> None:
    def data(noise: int, b: int) -> dict[str, list[Exchange]]:
        return {"a": [exchange([{"stamp": noise}])], "b": [exchange([{"stamp": b}])]}

    refs = [save(tmp_path / str(i), data(i, 2)) for i in range(2)]
    run = save(tmp_path / "run", data(3, 4))
    assert not AnswerReport.compare(refs, run).changes


@pytest.mark.parametrize("match", ["literal", "shape"])
@pytest.mark.parametrize("scenario", ["M1", "M2", "M2c", "M11"])
def test_swapped_fields_stay_with_their_list_item(tmp_path: Path, match: str, scenario: str) -> None:
    def items(*pairs: tuple[str, Any]) -> list[Exchange]:
        field = "tags" if scenario == "M11" else "price"
        return [exchange({"items": [{"name": n, field: v} for n, v in pairs]}, "/pets")]

    prices = items(("b", 1), ("c", 2))
    more = items(("a", 9), ("b", 1), ("c", 2))
    swap = items(("b", 2), ("c", 1))
    first, second, run = {"t1": prices}, {"t1": more}, {"t1": swap}
    if scenario == "M2":
        first["t2"], second["t2"], run = prices, prices, {"t1": prices, "t2": swap}
    elif scenario == "M2c":
        first, second, run = {"t2": prices}, {"t2": prices}, {"t2": swap}
    elif scenario == "M11":
        first = {"t1": items(("b", ["x", "y"]), ("c", ["z"]))}
        second = {"t1": items(("a", ["q"]), ("b", ["x", "y"]), ("c", ["z"]))}
        run = {"t1": items(("b", ["x", "z"]), ("c", ["y"]))}
    refs = [save(tmp_path / "first", first), save(tmp_path / "second", second)]
    for ref in refs:
        assert not AnswerReport.compare(refs, ref, match).changes
    changed = "suite.Api.t2" if scenario in {"M2", "M2c"} else "suite.Api.t1"
    report = AnswerReport.compare(refs, save(tmp_path / "run", run), match)
    assert list(report.changes) == [changed]
    assert [c.path for c in report.changes[changed]] == ['$["items"][*]#item'] * 2


@pytest.mark.parametrize("match", ["literal", "shape"])
@pytest.mark.parametrize(
    ("first", "second", "run", "changed"),
    [("ab", "ba", "ba", False), ("aab", "aab", "abb", True), ("ab", "ab", "aab", True)],
    ids=["06-order", "07a-duplicate-loss", "07b-extra-duplicate"],
)
def test_unordered_lists_keep_duplicate_counts(
    tmp_path: Path, match: str, first: str, second: str, run: str, changed: bool
) -> None:
    def recorded(label: str, names: str) -> Path:
        return save(tmp_path / label, {"a": [exchange({"items": [{"name": name} for name in names]})]})

    refs = [recorded("first", first), recorded("second", second)]
    for ref in refs:
        assert not AnswerReport.compare(refs, ref, match).changes
    assert bool(AnswerReport.compare(refs, recorded("run", run), match).changes) is changed


@pytest.mark.parametrize("match", ["literal", "shape"])
def test_request_and_header_literals_used_as_keys_are_hidden(tmp_path: Path, match: str) -> None:
    query = 'quoted"]café'
    header = "header-example"

    def record(label: str, v: int) -> Path:
        body = {
            query: {"age": v},
            "keys": {"prefix " + header: v},
            "rows": [{query: {header: v}}],
            "accessToken": {"response-only": v},
        }
        ex = exchange(body, "/users?" + urlencode({"q": query}))
        req = dataclasses.replace(ex.request, headers=Headers((("X-Key", header),)))
        return save(tmp_path / label, {"a": [dataclasses.replace(ex, request=req)]})

    refs = [record("first", 1), record("second", 1)]
    report = AnswerReport.compare(refs, record("run", 2), match)
    rows = report.changes["suite.Api.a"]
    paths = {c.path for c in rows}
    assert paths == {
        '$["<redacted>"]["age"]',
        '$["keys"]["<redacted>"]',
        '$["rows"][*]["<redacted>"]["<redacted>"]',
        '$["rows"][*]#item',
        '$["accessToken"]["<redacted>"]',
    }
    assert [(c.reference, c.new) for c in rows if c.path.endswith("#item")] == [("<redacted>", "<redacted>")]
    raw = json.dumps(report.json())
    assert "quoted" not in raw and header not in raw and "response-only" not in raw


def test_projected_nested_numbers_keep_exact_values(tmp_path: Path) -> None:
    digits = b"9" * 5100
    decimal = b"1.00000000000000000000000000001"

    def nested(integer: bytes, fraction: bytes) -> Exchange:
        return exchange(b'[{"numbers":[' + integer + b"," + fraction + b",1e500]}]")

    refs = [save(tmp_path / str(i), {"a": [nested(digits, decimal)]}) for i in range(2)]
    equivalent = save(tmp_path / "equal", {"a": [nested(digits + b".0", decimal + b"0")]})
    assert not AnswerReport.compare(refs, equivalent).changes
    changed = save(tmp_path / "changed", {"a": [nested(digits[:-1] + b"8", decimal[:-1] + b"2")]})
    changes = AnswerReport.compare(refs, changed).changes["suite.Api.a"]
    leaves = {c.reference: c.new for c in changes if c.path == '$[*]["numbers"][*]'}
    assert leaves == {digits.decode(): digits[:-1].decode() + "8", decimal.decode(): decimal[:-1].decode() + "2"}
    assert any(c.path == "$[*]#item" for c in changes)


def test_moving_field_drops_out_of_items_with_stable_prices(tmp_path: Path) -> None:
    def data(names: str, prices: list[int], stamp: int) -> dict[str, list[Exchange]]:
        return {"a": [exchange([{"name": n, "price": p, "time": stamp} for n, p in zip(names, prices, strict=True)])]}

    refs = [
        save(tmp_path / "r1", data("bc", [1, 2], 7)),
        save(tmp_path / "r2", data("cba", [2, 1, 9], 8)),
    ]
    ordinary = save(tmp_path / "ordinary", data("cb", [2, 1], 10))
    swapped = save(tmp_path / "swapped", data("cb", [1, 2], 10))
    for mode in ("literal", "shape"):
        for control in [*refs, ordinary]:
            assert not AnswerReport.compare(refs, control, mode).changes
        rows = AnswerReport.compare(refs, swapped, mode).changes["suite.Api.a"]
        assert [(c.path, c.reference, c.new) for c in rows] == [
            ("$[*]#item", '{"name":"b","price":1}', '{"name":"b","price":2}'),
            ("$[*]#item", '{"name":"c","price":2}', '{"name":"c","price":1}'),
        ]
