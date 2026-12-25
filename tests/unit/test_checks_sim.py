"""How Phase 9 compares the simulator with the lab, on ratios of real runs."""

from afb.checks.p9 import compare

PAPER = ([1.104, 1.134, 1.110], [1.078, 1.105, 1.090])  # (simulator, lab), by seed
TUNED = ([1.104, 1.101, 1.104], [1.095, 1.093, 1.095])


def ended(*sides):
    return tuple([{"jct_ratio": x} for x in side] for side in sides)


def cut(*sides):
    return tuple([{"jct_ratio_above": x} for x in side] for side in sides)


NOCC = cut([67.4, 33.7, 33.7], [67.4, 40.4, 33.7])


def test_profiles_whose_lab_seeds_overlap_are_a_tie_and_have_no_order():
    ok, shown = compare({"nocc": NOCC, "paper": ended(*PAPER), "tuned": ended(*TUNED)})
    assert ok
    assert "paper and tuned tie in the lab" in shown
    assert "nocc above 45 vs above 47, no run finished" in shown


def test_the_simulator_must_have_the_order_the_lab_can_tell():
    late = [1.17, 1.16, 1.18]
    ok, shown = compare({"late": ended([1.09] * 3, late), "tuned": ended(*TUNED)})
    assert not ok and "tie" not in shown
    assert compare({"late": ended(late, late), "tuned": ended(*TUNED)})[0]


def test_a_mean_more_than_20_percent_off_is_no_match():
    assert not compare({"paper": ended([1.31] * 3, [1.09] * 3)})[0]
    assert not compare({"paper": ended([0.87] * 3, [1.09] * 3)})[0]
    assert compare({"paper": ended([1.30] * 3, [1.09] * 3)})[0]


def test_a_run_that_ends_on_one_side_only_is_no_match():
    assert compare({"nocc": NOCC})[0]
    assert not compare({"nocc": (ended([1.43] * 3)[0], NOCC[1])})[0]
    assert not compare({"nocc": (NOCC[0], ended([1.43] * 3)[0])})[0]
    assert not compare({"nocc": ([{"jct_ratio": 1.43}, *NOCC[0][1:]], NOCC[1])})[0]
