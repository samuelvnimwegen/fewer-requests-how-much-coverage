import pytest

from lesstests.repair.loop import OutOfRuns, Repair, RepairLoop

PLAN = ["a1", "a2", "a3", "a4", "a5", "a6", "a7", "b1", "b2", "b3", "c1", "c2"]
SCOPE = {test: test[0] for test in PLAN}


class FakeSuite:
    """A made up suite whose state lives inside one scope.

    `a5` and `a7` need the key `a2` makes. `b3` fails while the thing `b1` makes is still there, and `b2`
    removes it. `c2` needs both `c0` and `c1`, and no test fixes `d1`.
    """

    def __init__(self) -> None:
        self.runs: list[list[str]] = []

    def __call__(self, tests: list[str]) -> set[str]:
        self.runs.append(list(tests))
        red: set[str] = set()
        made: set[str] = set()
        for test in tests:
            if test in {"a2", "b1", "c0", "c1"}:
                made.add(test)
            if test == "b2":
                made.discard("b1")
            if (
                (test in {"a5", "a7"} and "a2" not in made)
                or (test == "b3" and "b1" in made)
                or (test == "c2" and not {"c0", "c1"} <= made)
                or test == "d1"
            ):
                red.add(test)
        return red


def test_a_test_that_needs_an_earlier_test_gets_it_back() -> None:
    """Requirement: Of the dropped tests before the red test, only the one that makes its state returns."""
    suite = FakeSuite()
    loop = RepairLoop(PLAN, SCOPE, ["a1", "a5", "a6", "b3"], suite)
    repair = loop.repair("a5")
    assert loop.repairs == [repair]
    assert (repair.repaired, repair.added, repair.candidates) == (True, ["a2"], ["a2", "a3", "a4"])
    assert loop.repaired_list() == ["a1", "a2", "a5", "a6", "b3"]
    assert all(SCOPE[test] == "a" for run in suite.runs for test in run)


def test_a_test_that_needs_a_cleaner_gets_the_cleaner_back() -> None:
    """Requirement: A dropped test between two kept tests that removes state is found the same way."""
    repair = RepairLoop(PLAN, SCOPE, ["b1", "b3"], FakeSuite()).repair("b3")
    assert (repair.repaired, repair.added) == (True, ["b2"])


def test_a_test_with_no_candidate_stays_red_without_a_run() -> None:
    """Requirement: With no dropped test before it in its scope there is nothing to try."""
    suite = FakeSuite()
    loop = RepairLoop(PLAN, SCOPE, ["c1", "c2"], suite)
    repair = loop.repair("c1")
    assert (repair.repaired, repair.added, repair.runs, suite.runs) == (False, [], 0, [])
    assert loop.repaired_list() == ["c1", "c2"]


def test_a_test_that_stays_red_with_every_candidate_back_is_reported() -> None:
    """Requirement: One run with all candidates settles it, and nothing is added."""
    plan = ["d0", "d1"]
    loop = RepairLoop(plan, dict.fromkeys(plan, "d"), ["d1"], FakeSuite())
    repair = loop.repair("d1")
    assert (repair.repaired, repair.finished, repair.added, repair.runs) == (False, True, [], 1)
    assert loop.repaired_list() == ["d1"]


def test_a_fix_of_two_tests_keeps_both() -> None:
    """Requirement: When no single test is enough, the smallest set that works is kept."""
    plan = ["c0", "cx", "c1", "cy", "c2"]
    repair = RepairLoop(plan, dict.fromkeys(plan, "c"), ["c2"], FakeSuite()).repair("c2")
    assert (repair.repaired, repair.added) == (True, ["c0", "c1"])


def test_shrinking_finds_one_of_many_in_few_runs() -> None:
    """Requirement: Halving finds one needed test among nineteen in about twice the binary logarithm of runs."""
    plan = [f"x{number:02d}" for number in range(20)]
    repair = RepairLoop(
        plan, dict.fromkeys(plan, "x"), ["x19"], lambda tests: set() if "x07" in tests else {"x19"}
    ).repair("x19")
    assert repair.added == ["x07"]
    assert repair.runs <= 12


def test_a_second_red_test_fixed_by_the_first_repair_adds_nothing() -> None:
    """Requirement: The loop looks before it adds, so one fix for two red tests brings back one test."""
    suite = FakeSuite()
    loop = RepairLoop(PLAN, SCOPE, ["a5", "a7"], suite)
    first, second = loop.repair_all(["a7", "a5"])
    assert (first.test, first.added) == ("a5", ["a2"])
    assert (second.test, second.repaired, second.added, second.runs) == ("a7", True, [], 1)
    assert loop.repaired_list() == ["a2", "a5", "a7"]


def test_the_look_before_adding_only_runs_after_a_repair_in_that_scope() -> None:
    """Requirement: A red test in a scope nothing was added to costs no extra run."""
    suite = FakeSuite()
    loop = RepairLoop(PLAN, SCOPE, ["a5", "b1", "b3"], suite)
    loop.repair_all(["a5", "b3"])
    assert ["b1", "b3"] not in suite.runs


def test_a_second_red_test_the_first_repair_did_not_fix_is_still_repaired() -> None:
    """Requirement: When the look finds the test still red, the loop goes on with the candidates."""
    plan = ["p1", "p2", "q1", "q2"]

    def run(tests: list[str]) -> set[str]:
        return {red for red, need in (("q1", "p1"), ("q2", "p2")) if red in tests and need not in tests}

    loop = RepairLoop(plan, dict.fromkeys(plan, ""), ["q1", "q2"], run)
    first, second = loop.repair_all(["q1", "q2"])
    assert (first.added, second.added) == (["p1"], ["p2"])


def test_a_run_with_no_result_counts_as_red() -> None:
    """Requirement: A lost run never makes a test look repaired."""
    repair = RepairLoop(PLAN, SCOPE, ["a5"], lambda tests: None).repair("a5")
    assert (repair.repaired, repair.added) == (False, [])


def test_out_of_runs_before_the_first_run_ends_unfinished() -> None:
    """Requirement: With no run left the test is unfinished and nothing is added."""

    def late(tests: list[str]) -> set[str]:
        raise OutOfRuns

    repair = RepairLoop(PLAN, SCOPE, ["a5"], late).repair("a5")
    assert (repair.finished, repair.repaired, repair.added) == (False, False, [])


def test_out_of_runs_while_shrinking_keeps_the_smallest_set_that_worked() -> None:
    """Requirement: A half that was green is kept when the shrink can not finish, not the whole candidate set."""
    suite = FakeSuite()

    def two_runs(tests: list[str]) -> set[str]:
        if len(suite.runs) == 2:
            raise OutOfRuns
        return suite(tests)

    loop = RepairLoop(PLAN, SCOPE, ["a5"], two_runs)
    repair = loop.repair("a5")
    assert (repair.finished, repair.repaired, repair.added) == (False, True, ["a1", "a2"])
    assert loop.repaired_list() == ["a1", "a2", "a5"]


def test_out_of_runs_right_after_the_first_green_run_keeps_every_candidate() -> None:
    """Requirement: With no shrink run at all, the set that worked is all candidates."""
    suite = FakeSuite()

    def one_run(tests: list[str]) -> set[str]:
        if suite.runs:
            raise OutOfRuns
        return suite(tests)

    repair = RepairLoop(PLAN, SCOPE, ["a5"], one_run).repair("a5")
    assert (repair.finished, repair.repaired, repair.added) == (False, True, ["a1", "a2", "a3", "a4"])


@pytest.mark.parametrize(
    ("parts", "expected"), [(2, [["a", "b", "c"], ["d", "e"]]), (7, [["a"], ["b"], ["c"], ["d"], ["e"]])]
)
def test_split_gives_near_equal_parts_and_no_empty_one(parts: int, expected: list[list[str]]) -> None:
    """Requirement: The longer parts come first, and asking for more parts than items gives one item each."""
    assert RepairLoop.split(["a", "b", "c", "d", "e"], parts) == expected


def test_an_attempt_that_cannot_start_does_not_count_as_a_run() -> None:
    def unavailable(tests: list[str]) -> set[str]:
        raise OutOfRuns

    repair = RepairLoop(PLAN, SCOPE, ["a5"], unavailable).repair("a5")
    assert not repair.finished
    assert repair.runs == 0


def test_repair_keeps_the_setup_needed_for_an_added_test() -> None:
    plan = ["setup", "write", "read"]

    def run(tests: list[str]) -> set[str]:
        failed: set[str] = set()
        if "setup" not in tests and "write" in tests:
            failed.add("write")
        if "write" not in tests:
            failed.add("read")
        return failed

    loop = RepairLoop(plan, dict.fromkeys(plan, ""), ["read"], run)
    repair = loop.repair("read")
    assert repair.added == ["setup", "write"]
    assert run(loop.repaired_list()) == set()


def test_a_failed_candidate_can_be_omitted_if_the_rest_still_work() -> None:
    plan = ["broken", "setup", "read"]

    def run(tests: list[str]) -> set[str]:
        failed = {"broken"} if "broken" in tests else set()
        if "setup" not in tests:
            failed.add("read")
        return failed

    loop = RepairLoop(plan, dict.fromkeys(plan, ""), ["read"], run)
    repair = loop.repair("read")
    assert repair.repaired
    assert repair.added == ["setup"]


def test_a_failing_writer_cannot_be_a_repair_on_its_own() -> None:
    plan = ["write", "read"]
    loop = RepairLoop(
        plan, dict.fromkeys(plan, ""), ["read"], lambda tests: {"write"} if "write" in tests else {"read"}
    )
    repair = loop.repair("read")
    assert not repair.repaired
    assert repair.added == []


def test_a_repair_keeps_the_cleanup_a_passing_test_now_needs() -> None:
    plan = ["write", "reset", "clean", "read"]

    def run(tests: list[str]) -> set[str]:
        if "write" not in tests:
            return {"read"}
        return set() if "reset" in tests else {"clean"}

    loop = RepairLoop(plan, dict.fromkeys(plan, ""), ["clean", "read"], run)
    repair = loop.repair_all(["read"])[0]
    assert repair.added == ["write", "reset"]
    assert run(loop.repaired_list()) == set()


def test_a_candidate_that_breaks_a_kept_test_can_still_be_dropped() -> None:
    plan = ["write", "noise", "read", "clean"]

    def run(tests: list[str]) -> set[str]:
        if "write" not in tests:
            return {"read"}
        return {"clean"} if "noise" in tests else set()

    loop = RepairLoop(plan, dict.fromkeys(plan, ""), ["clean", "read"], run)
    repair = loop.repair_all(["read"])[0]
    assert repair.added == ["write"]
    assert run(loop.repaired_list()) == set()


def test_several_failing_candidates_can_be_left_out_together() -> None:
    plan = ["x", "y", "write", "setup", "z", "read"]

    def run(tests: list[str]) -> set[str]:
        failed = {"x", "z"}.intersection(tests)
        if not {"write", "setup"}.issubset(tests):
            failed.add("read")
        return failed

    loop = RepairLoop(plan, dict.fromkeys(plan, ""), ["read"], run)
    repair = loop.repair_all(["read"])[0]
    assert repair.added == ["write", "setup"]
    assert run(loop.repaired_list()) == set()


def test_trying_every_complement_does_not_scan_each_part_for_each_id() -> None:
    comparisons = 0

    class TestId(str):
        __hash__ = str.__hash__

        def __eq__(self, other: object) -> bool:
            nonlocal comparisons
            comparisons += 1
            return super().__eq__(other)

    plan: list[str] = [TestId(str(i)) for i in range(129)]
    attempts: list[list[str]] = []

    def run(tests: list[str]) -> set[str]:
        attempts.append(tests)
        return set() if len(tests) == len(plan) else {plan[-1]}

    repair = RepairLoop(plan, dict.fromkeys(plan, ""), plan[-1:], run).repair(plan[-1])
    assert repair.added == plan[:-1]
    assert attempts[-1] == plan[:-2] + plan[-1:]
    assert len({tuple(attempt) for attempt in attempts}) == len(attempts)
    assert comparisons < 10 * len(plan)


def test_shrink_returns_the_working_subset_it_records() -> None:
    loop = RepairLoop(PLAN, SCOPE, ["a5"], FakeSuite())
    repair = Repair("a5", ["a1", "a2"])
    assert loop.shrink("a5", repair.candidates, repair) == repair.added == ["a2"]


def test_a_second_repair_cannot_break_the_first_one() -> None:
    plan = ["setup", "first", "change", "second"]

    def run(tests: list[str]) -> set[str]:
        if "change" in tests:
            return {"first"}
        return {"second"} if "setup" in tests else {"first", "second"}

    loop = RepairLoop(plan, dict.fromkeys(plan, "api"), ["first", "second"], run)
    first, second = loop.repair_all(["first", "second"])
    assert first.repaired and not second.repaired
    assert loop.repaired_list() == ["setup", "first", "second"]


def test_shrink_finds_three_required_tests_within_the_run_budget() -> None:
    plan = ["a", "b", "c", "d", "e", "f", "red"]
    attempts = 0

    def run(tests: list[str]) -> set[str]:
        nonlocal attempts
        if attempts == 19:
            raise OutOfRuns
        attempts += 1
        return set() if {"a", "c", "d"}.issubset(tests) else {"red"}

    repair = RepairLoop(plan, dict.fromkeys(plan, "api"), ["red"], run).repair("red")
    assert repair.repaired and repair.added == ["a", "c", "d"]
