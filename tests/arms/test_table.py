from dataclasses import replace

import pytest
from fake_arms import LIMITS, blind, tables
from fake_reading import rule

from lesstests.arms.handin import BlindLevel, FaultSetRef, Origin, SizeLimits, SuiteSize
from lesstests.arms.reading import Count, ReadingRule, RunReading, SystemRules
from lesstests.arms.scoring import ArmKind, AuditAnswer, KillTable, KillTables
from lesstests.arms.table import ArmTable
from lesstests.arms.verdict import Verdict


def make_table() -> ArmTable:
    kills = tables()
    old = kills.score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    controls = [
        replace(old, healthy_passed=5, healthy_runs=5, size=SuiteSize(4, 4, 900, 0), limits=SizeLimits(99, 999)),
        kills.score("selected-50-0", ArmKind.REDUCE, ["t1", "t2"]),
    ]
    runs = [
        blind("opus", 1, 9, 4),
        blind("opus", 2, 9, 4),
        blind("neon", 1, 6, 2, level=BlindLevel.DID_NOT, false_alarms=1, harmless=10),
    ]
    return ArmTable("petstore", rule(), [*controls, *runs])


def rows(text: str) -> dict[str, list[str]]:
    return {line.split(" | ")[0][2:]: line.split(" | ") for line in text.splitlines() if line.startswith("| ")}


def test_blind_rows_sit_next_to_the_controls() -> None:
    """Requirement: One table holds controls and blind runs, with the level and the origin of each fault set."""
    text = make_table().markdown(picks=20, seed=1)
    header = next(line for line in text.splitlines() if line.startswith("| Arm |"))
    assert "mutants of 9 (made here)" in header
    assert "answers of 4 (made here)" in header
    assert "benchmark of 2 (public)" in header
    assert header.endswith("| Beats a pick of its size | Beats the pick of 2 |")
    found = rows(text)
    assert found["selected-50-0"][1] == "reduce"
    assert found["petstore-opus-1"][1:8] == ["blind rewrite", "could not", "2", "2", "40", "5 of 5", "9"]
    assert found["petstore-opus-1"][-4:] == ["yes", "yes", "yes", "yes |"]
    assert found["petstore-neon-1"][2] == "did not"
    assert "1 of 10" in found["petstore-neon-1"]


def test_ruling_one_is_in_the_main_columns() -> None:
    """Requirement: A measured old suite outside the limits reads valid and keeps, with the ruling under the table."""
    text = make_table().markdown(picks=20, seed=1)
    assert rows(text)["old suite"][-4:] == ["yes", "yes", "no", "yes |"]
    assert ArmTable.RULING in text
    assert "limits waived" not in text


def test_pending_shows_its_reason() -> None:
    """Requirement: A verdict without evidence prints pending and why."""
    text = make_table().markdown(picks=20, seed=1)
    assert rows(text)["selected-50-0"][-4] == "pending: healthy runs not measured"


def test_picks_and_models_are_summed_up() -> None:
    """Requirement: The table shows the best and random picks at the contest size, each model and every pair."""
    text = make_table().markdown(picks=20, seed=1)
    assert "## Picks of 2 old tests" in text
    assert "| 2 | mutants | 8 |" in text
    assert "| opus | 2 | 2 | 2 | 2 | 0 | 9, 9, 9 | 4, 4, 4 | 0, 0, 0 |" in text
    assert "* opus against neon: differ: opus above (spread mutants 0 against 0, answers 0 against 0)" in text
    assert text == make_table().markdown(picks=20, seed=1)


def test_edge_cases_still_print() -> None:
    """Requirement: Zero draws, no fault sets and a pick larger than the pool all print without a crash."""
    assert "| 2 | mutants | 8 |  |" in make_table().markdown(picks=0)
    empty = ArmTable("petstore", ReadingRule(SystemRules(LIMITS, 5), KillTables((), ())), [blind("opus", 1, 0, 0)])
    header = next(line for line in empty.markdown(picks=3).splitlines() if line.startswith("| Arm |"))
    assert header.count("|") == 13
    wide = ArmTable("petstore", ReadingRule(SystemRules(SizeLimits(9, 50), 5), tables()), [])
    assert "| 9 | mutants | 9 |" in wide.markdown(picks=3)


def test_names_must_be_unique() -> None:
    """Requirement: Two arms cannot share a row name."""
    with pytest.raises(ValueError, match="own name"):
        ArmTable("petstore", rule(), [blind("opus", 1, 9, 4), blind("opus", 1, 0, 0)])


def test_sampled_tables_and_odd_labels_are_marked() -> None:
    """Requirement: A sampled table shows its best pick as a lower bound, and a pipe in a name cannot break a row."""
    text = ArmTable("petstore", rule(complete=False), [blind("a|b", 1, 9, 4, name="a|b")]).markdown(picks=2)
    assert "| 2 | answers | at least 3 |" in text
    assert "| a\\|b |" in text
    assert "| a\\|b | 1 | 1 |" in text
    assert "No blind run has a model" not in text
    with pytest.raises(ValueError, match="cannot be negative"):
        make_table().markdown(picks=-1)


def test_a_small_pool_and_missing_models_are_explained() -> None:
    """Requirement: A pick larger than the pool and blind runs without a model say so in the table."""
    rules = ReadingRule(SystemRules(SizeLimits(9, 50), 5), tables())
    text = ArmTable("petstore", rules, [replace(blind("x", 1, 0, 0), model=None)]).markdown(picks=1)
    assert "The pool holds only 4 old tests" in text
    assert "No blind run has a model" in text
    assert alone_paragraph(text, "No blind run has a model")


def alone_paragraph(text: str, start: str) -> bool:
    """Tell whether the line that begins with `start` is a paragraph of its own and the model table has no grid.

    Returns:
        True when it is.
    """
    lines = text.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith(start))
    return lines[at - 1] == "" and lines[at + 1] == "" and not any(line.startswith("| Model |") for line in lines)


def sampled(pool: tuple[str, ...], killers: dict[str, frozenset[str]], complete: bool) -> ReadingRule:
    table = KillTable(FaultSetRef("mutants", Origin.MADE_HERE, "x"), killers, complete)
    return ReadingRule(SystemRules(SizeLimits(1, 50), 5), KillTables((table,), pool))


def test_a_pick_on_a_sampled_table_leaves_its_faults_unknown() -> None:
    """Requirement: Picking untried C on a sampled table leaves x and y unknown, and random picks say at least."""
    rules = sampled(("A", "B", "C"), {"x": frozenset({"A"}), "y": frozenset({"B"})}, complete=False)
    pick = rules.tables.score("pick C", ArmKind.REDUCE, ["C"])
    assert rules.count(pick, rules.tables.tables[0]) == Count(0, 2)
    line = next(row for row in ArmTable("x", rules, [pick]).markdown(picks=3).splitlines() if row.startswith("| 1 |"))
    assert line.startswith("| 1 | mutants | at least 1 | at least ")


def test_random_quartiles_stay_inside_the_observed_range() -> None:
    """Requirement: Two draws that catch 0 and 1 give quartiles between 0 and 1."""
    rules = sampled(("A", "B"), {"x": frozenset({"A"})}, complete=True)
    assert sorted(rules.tables.random_picks(1, 2, 4)["mutants"]) == [0, 1]
    text = ArmTable("x", rules, []).markdown(picks=2, seed=4)
    assert "| 1 | mutants | 1 | 0, 0.25, 0.5, 0.75, 1 |" in text


def test_ruling_four_is_named_under_the_fastapi_table_only() -> None:
    """Requirement: Only the FastAPI table says the K24 guard list is not a fault set of K27."""
    fastapi = ArmTable("fastapi", rule(), [blind("opus", 1, 9, 4)]).markdown(picks=0)
    assert f"{ArmTable.RULING} {ArmTable.FASTAPI}" in fastapi
    assert ArmTable.RULING in make_table().markdown(picks=0)
    assert "Ruling 4" not in make_table().markdown(picks=0)


def test_a_marked_run_shows_its_note() -> None:
    """Requirement: A run collected at the limit says so in its level cell and in a line under the table."""
    note = "collected at the limit, one pass"
    marked = blind("neon", 1, 9, 4, level=BlindLevel.DID_NOT, note=note)
    text = ArmTable("petstore", rule(), [blind("opus", 1, 9, 4), marked]).markdown(picks=2)
    assert rows(text)["petstore-neon-1"][2] == f"did not, {note}"
    assert rows(text)["petstore-opus-1"][2] == "could not"
    assert f"Marked runs: petstore-neon-1 ({note}). {ArmTable.LEAVE}" in text
    assert "Every count below has them" not in text
    assert "Marked runs" not in make_table().markdown(picks=2)


def test_a_model_with_marked_runs_is_also_shown_without_them() -> None:
    """Requirement: By Rulings 7 and 8 the totals of a model are shown with and without its scored marked runs."""
    runs = [blind("neon", 1, 9, 4, note="collected at the limit"), blind("neon", 2, 6, 2), blind("opus", 1, 9, 4)]
    text = ArmTable("petstore", rule(), runs).markdown(picks=2)
    assert "| neon | 2 | 2 | 1 | 1 | 0 | 6, 7.5, 9 | 2, 3, 4 | 0, 0, 0 |" in text
    assert "| neon without marked runs | 1 | 1 | 0 | 0 | 0 | 6, 6, 6 | 2, 2, 2 | 0, 0, 0 |" in text
    assert "| opus without marked runs |" not in text
    alone = ArmTable("petstore", rule(), [blind("neon", 1, 9, 4, note="seen")]).markdown(picks=2)
    assert "| neon without marked runs | 0 | 0 | 0 | 0 | 0 | none | none | none |" in alone


def test_a_model_note_goes_with_every_comparison() -> None:
    """Requirement: By Ruling 8 a sentence on a model follows every pair, also pairs without it, and only there."""
    runs = [blind("opus", 1, 9, 4), blind("neon", 1, 6, 2), blind("sol", 1, 6, 2)]
    note = "The runs of opus are not fully independent."
    text = ArmTable("petstore", rule(), runs, {"opus": note}).markdown(picks=2)
    pairs = [line for line in text.splitlines() if " against " in line and line.startswith("* ")]
    assert [line.endswith(f". {note}") for line in pairs] == [True, True, True]
    assert pairs[2].startswith("* neon against sol:")
    assert text.count(note) == 3
    with pytest.raises(ValueError, match="names no model of a blind run: astra"):
        ArmTable("petstore", rule(), runs, {"astra": note})


def test_a_strict_count_is_shown_beside_the_count() -> None:
    """Requirement: By Ruling 9 the strict count sits beside the count, and the cell says when the two differ."""
    assert str(Count(29, 0, 29)) == "29 (strict 29)"
    assert str(Count(29, 1, 28)) == "29 (1 not measured, strict 28, the counts differ)"
    assert str(Count(29, 1)) == "29 (1 not measured)"
    assert str(Count(30, 0, 29, 1)) == "30 (strict 29 with 1 not measured, the counts differ)"


def test_audit_answers_get_their_own_columns() -> None:
    """Requirement: By Ruling 2 a blind run shows what it saw and if it stayed inside the kit, with the full note."""
    seen = AuditAnswer(yes=True, note="a pass line | of another run\nno code")
    unseen = AuditAnswer(yes=False)
    runs = [blind("opus", 1, 9, 4, saw=seen), blind("opus", 2, 9, 4, saw=unseen), blind("neon", 1, 9, 4)]
    old = tables().score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    text = ArmTable("petstore", rule(), [old, *runs]).markdown(picks=2)
    header = next(line for line in text.splitlines() if line.startswith("| Arm |"))
    assert "| Level | Saw faults, scores or earlier results | Stayed inside the kit | Tests |" in header
    found = rows(text)
    assert found["petstore-opus-1"][3:6] == ["yes (note 1)", "not reported", "2"]
    assert found["petstore-opus-2"][3:5] == ["no", "not reported"]
    assert found["petstore-neon-1"][3:5] == ["not reported", "not reported"]
    assert found["old suite"][3:5] == ["", ""]
    assert len(found["petstore-opus-1"]) == len(header.split(" | "))
    assert "Blind means" not in text
    assert "1. petstore-opus-1, saw faults, scores or earlier results: a pass line \\| of another run no code" in text
    assert "Marked runs: petstore-opus-1 (saw faults, scores or earlier results)." in text
    assert "| opus without marked runs | 1 |" in text
    assert "Saw faults" not in make_table().markdown(picks=2)


def test_a_note_with_a_pipe_or_a_line_break_keeps_its_row() -> None:
    """Requirement: A note with a pipe or a line break stays in its own cell."""
    text = ArmTable("petstore", rule(), [blind("opus", 1, 9, 4, note="saw a|b\nline")]).markdown(picks=2)
    assert rows(text)["petstore-opus-1"][2] == "could not, saw a\\|b line"
    assert "Marked runs: petstore-opus-1 (saw a\\|b line)." in text


def test_pairs_use_the_marked_runs_too() -> None:
    """Requirement: A scored marked run below the other model takes away a difference its unmarked runs show."""
    runs = [blind("neon", 1, 9, 4), blind("neon", 2, 3, 1, note="collected at the limit"), blind("opus", 1, 6, 2)]
    text = ArmTable("petstore", rule(), runs).markdown(picks=2)
    assert "* neon against opus: no clear difference (spread mutants 6 against 0, answers 3 against 0)" in text
    assert "The pairs use all runs, marked runs too." in text
    alone = ArmTable("petstore", rule(), [runs[0], runs[2]]).markdown(picks=2)
    assert "* neon against opus: differ: neon above (spread mutants 0 against 0, answers 0 against 0)" in alone
    assert "The pairs use all runs" not in alone


def test_audit_notes_are_numbered_in_the_order_of_the_rows() -> None:
    """Requirement: A cell holds only the answer and a reference, and the notes follow the table once in row order."""
    old = tables().score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    runs = [
        blind("opus", 1, 9, 4, saw=AuditAnswer(False, "only its own runs"), inside_kit=AuditAnswer(False, "a bridge")),
        replace(old, note="control provenance"),
        blind("opus", 2, 9, 4, saw=AuditAnswer(False), inside_kit=AuditAnswer(True, "own processes")),
    ]
    text = ArmTable("petstore", rule(), runs).markdown(picks=2)
    assert rows(text)["petstore-opus-1"][3:5] == ["no (note 1)", "no (note 2)"]
    assert rows(text)["old suite"][2:5] == ["control provenance", "", ""]
    assert rows(text)["petstore-opus-2"][3:5] == ["no", "yes (note 3)"]
    lines = text.splitlines()
    notes = [line for line in lines if line[:3] in ("1. ", "2. ", "3. ")]
    assert notes == [
        "1. petstore-opus-1, saw faults, scores or earlier results: only its own runs",
        "2. petstore-opus-1, stayed inside the kit: a bridge",
        "3. petstore-opus-2, stayed inside the kit: own processes",
    ]
    assert text.count("own processes") == 1
    last_row = next(line for line in lines if line.startswith("| petstore-opus-2"))
    assert lines.index("Audit notes:") > lines.index(last_row)


def test_a_reason_all_verdicts_wait_for_is_given_once() -> None:
    """Requirement: A row whose four verdicts wait for the same reason names it in the first cell only."""
    waiting = blind("opus", 1, 9, 4, waiting="run not scored yet")
    text = ArmTable("petstore", rule(), [waiting]).markdown(picks=2)
    assert rows(text)["petstore-opus-1"][-4:] == ["pending: run not scored yet", "pending", "pending", "pending |"]
    assert rows(make_table().markdown(picks=2))["petstore-opus-1"][-4:] == ["yes", "yes", "yes", "yes |"]


@pytest.mark.parametrize(
    "found",
    [
        [Verdict.pending("a"), Verdict.pending("b"), Verdict.pending("c"), Verdict.pending("d")],
        [Verdict(True), Verdict.pending("a"), Verdict(False), Verdict.pending("a")],
    ],
)
def test_different_or_partly_pending_reasons_are_all_kept(found: list[Verdict]) -> None:
    """Requirement: Only four verdicts that wait for one reason are shortened. Other rows keep every reason."""
    assert ArmTable._verdicts(RunReading(*found)) == [verdict.word for verdict in found]


def test_a_noted_control_does_not_promise_a_row_without_it() -> None:
    """Requirement: Only a marked blind run with a model gets a model row without it. A noted control keeps its note."""
    old = tables().score("old suite", ArmKind.OLD_SUITE, ["t1", "t2", "t3", "t4"])
    text = ArmTable("petstore", rule(), [replace(old, note="control provenance"), blind("opus", 1, 9, 4)]).markdown()
    assert rows(text)["old suite"][2] == "control provenance"
    assert "\nMarked runs: old suite (control provenance).\n" in text
    assert ArmTable.LEAVE not in text
    assert "without marked runs" not in text
    assert "The pairs use all runs" not in text
    nameless = ArmTable("petstore", rule(), [replace(blind("opus", 1, 9, 4), model=None, note="collected")]).markdown()
    assert "\nMarked runs: petstore-opus-1 (collected).\n" in nameless
    assert ArmTable.LEAVE not in nameless
    assert "The pairs use all runs" not in nameless


def strict(count: int) -> dict[str, frozenset[str]]:
    """Make a strict count of `count` mutants.

    Returns:
        The catches of the set `mutants`.
    """
    return {"mutants": frozenset(f"m{i}" for i in range(count))}


def test_a_model_row_shows_the_strict_range_beside_the_loose_range() -> None:
    """Requirement: By Ruling 9 every model row gives the strict range beside the loose range it is read on."""
    unscored = blind("neon", 3, 0, 0, caught={}, missed={}, waiting="run not scored yet")
    runs = [blind("neon", 1, 9, 4, strict=strict(8)), blind("neon", 2, 6, 2, strict=strict(5), note="x"), unscored]
    text = ArmTable("petstore", rule(), runs).markdown(picks=2)
    mutants, answers = "6, 7.5, 9 over 2 of 3 runs (strict 5, 6.5, 8)", "2, 3, 4 over 2 of 3 runs"
    assert f"| neon | 3 | 2 | 1 | 1 | 1 | {mutants} | {answers} |" in text
    assert "| neon without marked runs | 2 | 1 | 1 | 1 | 1 | 9, 9, 9 over 1 of 2 runs (strict 8, 8, 8) |" in text
    assert ArmTable.MODELS in text


def test_a_scored_run_without_a_strict_count_keeps_the_strict_range_of_the_others() -> None:
    """Requirement: A scored run without a strict count narrows only the strict range, and the cell says so."""
    runs = [blind("neon", 1, 9, 4, strict=strict(8)), blind("neon", 2, 6, 2)]
    text = ArmTable("petstore", rule(), runs).markdown(picks=2)
    assert "| neon | 2 | 2 | 1 | 1 | 0 | 6, 7.5, 9 (strict 8, 8, 8 over 1 of 2 runs) | 2, 3, 4 |" in text


def test_a_pair_gives_a_spread_only_when_every_run_has_a_count() -> None:
    """Requirement: A model with an unscored run has no known spread, and a reason all pairs share is given once."""
    unscored = blind("opus", 2, 0, 0, caught={}, missed={}, waiting="run not scored yet")
    runs = [blind("opus", 1, 9, 4), unscored, blind("neon", 1, 6, 2)]
    text = ArmTable("petstore", rule(), runs).markdown(picks=2)
    assert "Every pair is pending: not every run was fully measured on mutants." in text
    spread = "spread mutants not known yet against 0, answers not known yet against 0"
    assert f"* opus against neon: pending ({spread})" in text
    mixed = ArmTable("petstore", rule(), [*runs, blind("sol", 1, 3, 1)]).markdown(picks=2)
    assert "Every pair is pending" not in mixed
    assert "Every pending pair waits for this: not every run was fully measured on mutants." in mixed
    assert mixed.count("fully measured on mutants") == 1
    assert f"* opus against neon: pending ({spread})" in mixed
    assert "* neon against sol: differ: neon above (spread mutants 0 against 0, answers 0 against 0)" in mixed


def test_a_run_not_fully_measured_makes_its_model_range_a_lower_bound_and_hides_its_spread() -> None:
    """Requirement: A model with a run not fully measured reads at least and has no known spread in a pair."""
    whole = blind("opus", 1, 8, 4, strict=strict(8))
    partial = blind("opus", 2, 8, 4, strict=strict(8), missed={"mutants": frozenset({"m9"})})
    runs = [whole, partial, blind("neon", 1, 6, 2), blind("neon", 2, 6, 2)]
    text = ArmTable("petstore", rule(public=False), runs).markdown(picks=2)
    assert rows(text)["petstore-opus-2"][7] == "8 (1 not measured, strict 8 with 1 not measured)"
    lower = "at least 8, 8, 8, 1 of these 2 runs not fully measured"
    assert f"| opus | 2 | 2 | 0 | 0 | 1 | {lower} (strict {lower}) | 4, 4, 4 |" in text
    assert "| neon | 2 | 2 | 0 | 0 | 0 | 6, 6, 6 | 2, 2, 2 |" in text
    assert "* opus against neon: pending (spread mutants not known yet against 0, answers 0 against 0)" in text
    assert ArmTable.MODELS_PARTIAL in text and ArmTable.MODELS_STRICT in text and ArmTable.PAIRS_KNOWN in text


def test_a_sampled_kill_table_reads_at_least_in_both_headings_and_has_no_spread() -> None:
    """Requirement: A sampled kill table may miss old catches, so its headings say at least and no spread is known."""
    text = ArmTable("petstore", rule(public=False, complete=False), make_table().blind).markdown(picks=2)
    assert "| answers of at least 4 (made here) |" in text
    assert "| Pending | mutants | answers (sampled, at least) |" in text
    assert "(spread mutants 0 against 0, answers not known yet against not known yet)" in text


def test_two_lines_under_the_table_explain_the_level_and_the_strict_count() -> None:
    """Requirement: The level line follows the last row, names the audit columns when there are any, and strict too."""
    lines = make_table().markdown(picks=2).splitlines()
    last = max(index for index, line in enumerate(lines) if line.startswith("| petstore-"))
    assert lines[last + 2].startswith("Kind names the arm a run was set up as. Level says how it was set up.")
    assert "audit" not in lines[last + 2]
    assert not any("strict" in line or "fully measured" in line for line in lines)
    seen = blind("opus", 1, 9, 4, saw=AuditAnswer(True), strict=strict(8))
    text = ArmTable("petstore", rule(), [seen, blind("opus", 2, 9, 4)]).markdown(picks=2)
    lines = text.splitlines()
    assert rows(text)["petstore-opus-1"][1:4] == ["blind rewrite", "could not", "yes"]
    assert rows(text)["petstore-opus-2"][3:5] == ["not reported", "not reported"]
    legend = next(line for line in lines if line.startswith("Kind names"))
    assert "Saw faults, scores or earlier results is yes when the record shows" in legend
    assert "Not reported means the study file gives no answer for that column." in legend
    assert "also a listing or the details of a file such as its mode, owner, size or date without its text" in legend
    assert "ordinary tool output that gives no such information" in legend
    strict_line = lines[lines.index(legend) + 2]
    assert "A loose count takes a fault when a test failed or errored while it was on." in strict_line
    assert "a failed or errored test reached the changed place" in strict_line
    assert "Only the loose count of a scored suite decides a verdict." in strict_line
    assert strict_line.endswith("The best pick of old tests still comes from the strict catches of the old tests.")
    assert "Blind means" not in text


def test_a_strict_result_left_unknown_by_a_final_error_qualifies_only_the_strict_numbers() -> None:
    """Requirement: A loose catch whose strict retry ended in an error keeps its loose count but not an exact strict."""
    vague = blind("opus", 1, 9, 4, strict=strict(8), strict_unknown={"mutants": frozenset({"m8"})})
    runs = [vague, blind("opus", 2, 9, 4, strict=strict(9)), blind("neon", 1, 6, 2)]
    text = ArmTable("petstore", rule(public=False), runs).markdown(picks=2)
    cells = rows(text)["petstore-opus-1"]
    assert cells[7] == "9 (strict 8 with 1 not measured, the counts differ)"
    assert cells[-4:] == ["yes", "yes", "yes", "yes |"]
    lower = "strict at least 8, 8.5, 9, 1 of these 2 runs not fully measured"
    assert f"| opus | 2 | 2 | 2 | 2 | 0 | 9, 9, 9 ({lower}) | 4, 4, 4 |" in text
    assert "* opus against neon: differ: opus above (spread mutants 0 against 0, answers 0 against 0)" in text


def test_the_level_legend_says_how_a_run_was_set_up_not_what_it_reached() -> None:
    """Requirement: Could not names the setup only, since a run set up so can still see something."""
    seen = blind("fable", 2, 9, 4, saw=AuditAnswer(True, "the pass line of another run"))
    text = ArmTable("petstore", rule(), [seen, blind("neon", 1, 9, 4, level=BlindLevel.DID_NOT)]).markdown(picks=2)
    assert rows(text)["petstore-fable-2"][2:4] == ["could not", "yes (note 1)"]
    legend = next(line for line in text.splitlines() if line.startswith("Kind names"))
    could = "own Unix user, set up to keep it away from the files of the study. How well that held for a run is in "
    assert could + "the audit columns and their notes. Did not means" in legend
    assert "folders of the experiment" not in text
    assert "Did not means it ran as the main user, so only its session record shows what it read." in legend
    assert "in fact" not in text and "say what the record shows, not what happened outside it" in legend
    assert "is no when the record shows that the maker got something back from outside its kit" in legend
    assert "An attempt that was refused, ordinary tool output that gives no such information, the maker's own" in legend
    assert "cannot tell whether something came back, the column gives no." in legend
    assert "a fault list, a score or a result of another run reached the maker while it could still change" in legend
    with pytest.raises(ValueError, match="Two model notes name one model"):
        ArmTable("petstore", rule(), [seen], {"Fable": "a", "fable": "b"})
    assert "could not reach" not in legend and "it did not" not in legend
    assert ArmTable.UNLISTED not in text and "void" not in text


def test_a_void_attempt_keeps_its_row_and_never_counts() -> None:
    """Requirement: By Ruling 11 a void attempt shows its reason and is left out of totals and pairs."""
    nothing = {"size": SuiteSize(None), "caught": {}, "missed": {}, "healthy_passed": None, "healthy_runs": None}
    neon = [
        blind("neon", 1, 9, 4, note="collected at the limit, one pass"),
        blind("neon", 2, 9, 4, note="collected at the limit, one pass"),
        blind("neon", 3, 0, 0, level=BlindLevel.DID_NOT, void="the bridge was broken", **nothing),
        blind("neon", 4, 9, 4),
    ]
    text = ArmTable("petstore", rule(), [*neon, blind("opus", 1, 9, 4)]).markdown(picks=2)
    cells = rows(text)["petstore-neon-3"]
    assert cells[2] == "did not, void, the bridge was broken"
    assert cells[3:7] == ["", "", "", ""] and cells[-4:] == ["void", "void", "void", "void |"]
    assert f"Void runs: petstore-neon-3 (the bridge was broken). {ArmTable.VOID}" in text
    assert "| neon | 3 | 3 | 3 | 3 | 0 | 9, 9, 9 | 4, 4, 4 | 0, 0, 0 |" in text
    assert "| neon without marked runs | 1 | 1 | 1 | 1 | 0 |" in text
    assert "* neon against opus: no clear difference (spread mutants 0 against 0" in text
    assert "The pairs use all runs but the void ones, marked runs too." in text
    assert f"Runs counts every run of the model that is not void, scored or not. {ArmTable.VOID} A range" in text


def test_a_void_attempt_is_never_marked_and_a_roster_of_void_attempts_says_none_counts() -> None:
    """Requirement: A note or a yes under Saw on a void attempt promises no row without marked runs."""
    nothing = {"size": SuiteSize(None), "caught": {}, "missed": {}, "healthy_passed": None, "healthy_runs": None}
    void = blind("neon", 3, 0, 0, note="x", saw=AuditAnswer(True, "y"), void="bridge broken", **nothing)
    text = ArmTable("petstore", rule(), [void, blind("neon", 4, 9, 4)]).markdown(picks=2)
    assert "Marked runs" not in text and "without marked runs" not in text and ArmTable.LEAVE not in text
    assert rows(text)["petstore-neon-3"][2:4] == ["could not, x, void, bridge broken", "yes (note 1)"]
    assert "1. petstore-neon-3, saw faults, scores or earlier results: y" in text
    alone = ArmTable("petstore", rule(), [void]).markdown(picks=2)
    assert "Every blind run is void, so no blind run counts." in alone
    assert alone_paragraph(alone, "Every blind run is void")
    assert "Marked runs" not in alone and "Give the study a registry" not in alone
