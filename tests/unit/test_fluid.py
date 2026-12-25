"""The max-min model against the exact numbers of spec Section 2.3."""

import itertools
import random
from dataclasses import replace

import pytest

from afb.collectives.schedule import Scenario
from afb.kpi.fluid import expected_ratio, finish_time, predict_ratio
from afb.lab.gen import load_fabric

SPINES = ("spine1", "spine2", "spine3", "spine4")


FABRIC = load_fabric()


def ratio(assignment, qps=1):
    """Step time ratio of the plain ring when its 4 x qps cross-rail subflows take these spines."""
    scn = Scenario(
        id="x",
        collective="ring_allreduce",
        cc_profile="nocc-deep",
        bytes=4 << 20,
        order="flat",
        qps_per_flow=qps,
    )
    cross = [(a, b, q) for a, b in ((1, 2), (3, 4), (5, 6), (7, 0)) for q in range(qps)]
    paths = [spine if isinstance(spine, tuple) else (spine,) for spine in assignment]
    return predict_ratio(scn, dict(zip(cross, paths, strict=True)), FABRIC)


@pytest.mark.parametrize(
    ("spines", "want"),
    [((1, 2, 3, 4), 1.0), ((1, 1, 2, 3), 2.0), ((1, 1, 2, 2), 2.0), ((3, 3, 3, 1), 3.0)]
    + [((2, 2, 2, 2), 4.0)],
)
def test_flows_that_share_an_uplink_share_its_rate(spines, want):
    assert ratio([f"spine{s}" for s in spines]) == pytest.approx(want)


def test_spraying_every_flow_over_all_spines_costs_nothing():
    assert ratio([SPINES] * 4) == pytest.approx(1.0)
    # One flow pinned to spine1 leaves 1/4 of three others there: 1.75 units on one uplink.
    assert ratio([("spine1",), SPINES, SPINES, SPINES]) == pytest.approx(1.75)


def test_the_mean_over_all_256_assignments_is_exactly_2_125():
    ratios = [ratio(a) for a in itertools.product(SPINES, repeat=4)]
    assert sum(ratios) / 256 == pytest.approx(2.125, abs=1e-12)
    # the distribution of spec Section 2.3 item 4
    counts = {k: sum(abs(r - k) < 1e-9 for r in ratios) for k in (1, 2, 3, 4)}
    assert counts == {1: 24, 2: 180, 3: 48, 4: 4}


@pytest.mark.parametrize(("qps", "want"), [(2, 1.765), (4, 1.537)])
def test_more_qps_per_flow_help_slowly(qps, want):
    rng = random.Random(20261224)
    n = 1000
    mean = sum(ratio([rng.choice(SPINES) for _ in range(4 * qps)], qps) for _ in range(n)) / n
    assert mean == pytest.approx(want, abs=0.03)


def test_a_subflow_that_finishes_leaves_its_share_to_the_others():
    # Two flows share a 10 unit/s link: 10 and 30 units. Both at 5 until t = 2, then 10 until 4.
    assert finish_time([(10, ("a",)), (30, ("a",))], {"a": 10}) == pytest.approx(4.0)


def test_max_min_gives_the_leftover_to_flows_that_can_use_it():
    # f1 is held to 1 by link b, so f2 gets the other 9 of link a: 90 of its 99 units in the 10 s
    # that f1 takes, then the last 9 at the full 10.
    flows = [(10, ("a", "b")), (99, ("a",))]
    assert finish_time(flows, {"a": 10, "b": 1}) == pytest.approx(10.9)


def alltoall(oversub):
    return Scenario(
        id="x", collective="alltoall", cc_profile="nocc-deep", bytes=4 << 20, oversub=oversub
    )


def balanced():
    """Every leaf spreads its 12 cross-rail flows evenly, 3 per spine."""
    spines, n = {}, {"leaf0": 0, "leaf1": 0}
    for src in range(8):
        for dst in range(8):
            if src != dst and FABRIC.path(src, dst) == "spine":
                leaf = FABRIC.gpus[src].leaf
                spines[src, dst, 0] = (SPINES[n[leaf] % 4],)
                n[leaf] += 1
    return spines


def test_balanced_all_to_all_still_fits_through_2_to_1_uplinks():
    """12 cross-rail flows per leaf are 3 per uplink. At R/2 each gets R/6, all its NIC allows.

    Spec Section 2.3 item 9 says 1.333, which is what 4 flows on one uplink give, not 3.
    """
    assert predict_ratio(alltoall(1), balanced(), FABRIC) == pytest.approx(1.0, abs=1e-9)
    assert predict_ratio(alltoall(2), balanced(), FABRIC) == pytest.approx(1.0, abs=1e-9)
    crowded = balanced()
    moved = next(k for k, spine in crowded.items() if spine == ("spine2",))
    crowded[moved] = ("spine1",)
    assert predict_ratio(alltoall(2), crowded, FABRIC) == pytest.approx(4 / 3, abs=1e-9)


def test_random_all_to_all_matches_the_spec_monte_carlo():
    rng = random.Random(20261224)
    keys = list(balanced())
    for oversub, want, tolerance in ((1, 1.023, 0.01), (2, 1.80, 0.04)):
        runs = [
            predict_ratio(alltoall(oversub), {k: (rng.choice(SPINES),) for k in keys}, FABRIC)
            for _ in range(300)
        ]
        assert sum(runs) / 300 == pytest.approx(want, abs=tolerance)


def test_rail_ring_needs_no_spine_and_has_ratio_one():
    scn = Scenario(id="x", collective="ring_allreduce", cc_profile="paper", bytes=4 << 20)
    assert predict_ratio(scn, {}, FABRIC) == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("change", "want"),
    [
        ({}, 2.125),
        ({"sport_mode": "worst"}, 4.0),
        ({"sport_mode": "aware"}, 1.0),
        ({"order": "rail"}, 1.0),
        ({"qps_per_flow": 2}, 1.765),
        ({"collective": "alltoall", "oversub": 2}, 1.80),
        ({"collective": "alltoall", "oversub": 2, "sport_mode": "aware"}, 1.0),
    ],
)
def test_expected_ratio_of_a_scenario_is_the_one_in_the_spec(change, want):
    scn = Scenario(
        id="x", collective="ring_allreduce", cc_profile="nocc-deep", bytes=4 << 20, order="flat"
    )
    assert expected_ratio(replace(scn, **change), FABRIC)[0] == pytest.approx(want, abs=0.03)
