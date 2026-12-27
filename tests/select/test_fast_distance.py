from lesstests.coverage.restcov import CoverageSet, SuiteCoverage
from lesstests.select.baselines import FastPlusPlus, SuiteTexts
from lesstests.select.selection import CoverageMatrix
from lesstests.subject.java import JavaTest


def test_a_near_match_keeps_a_chance_while_a_twin_does_not() -> None:
    a, b, c = tests = [JavaTest("small.Api", str(i)) for i in range(3)]
    phrase = "cat " * 50_000
    fast = FastPlusPlus(SuiteTexts(SuiteTexts.REQUESTS, {a: phrase, b: phrase, c: phrase + "dog"}))
    coverage = SuiteCoverage(dict.fromkeys(tests, CoverageSet()), CoverageSet(), {})
    matrix = CoverageMatrix(coverage, dict.fromkeys(tests, 1), tests)
    for seed in range(20):
        assert c in fast.draw(matrix, [a, b], seed)


def test_different_counts_survive_cancellation_and_scaled_twins_stay_equal() -> None:
    a = "cat " * 12_000 + "dog " * 12_001
    b = "cat " * 12_001 + "dog " * 12_002
    distances = FastPlusPlus._squared_distances([a, b, a * 3, "dog cat", "cat dog cat dog", ""])
    assert 0 < distances[0, 1] < 1e-14
    assert distances[0, 2] == distances[3, 4] == 0
    assert distances[2, 1] == distances[1, 0]
    assert distances[5, 5] == 0
