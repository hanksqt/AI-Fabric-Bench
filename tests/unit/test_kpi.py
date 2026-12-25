"""KPI arithmetic against numbers worked out by hand."""

import pytest

from afb.collectives.schedule import Scenario
from afb.kpi.metrics import (
    busbw_factor,
    ce_to_rate_cut_ns,
    convergence_ns,
    convergence_s,
    histogram_percentile,
    iteration_times_ns,
    jfi,
    mmr,
    unfinished,
)
from afb.kpi.roofline import ring_s, roofline_s, wire_bytes
from afb.kpi.stats import percentile, spread, summary

MS = 1_000_000
FAIR = 100


def test_convergence_is_the_start_of_the_first_three_fair_bins_in_a_row():
    # bins of 100 ms, two more flows join at 300 ms
    old = {0: 200, 1: 200, 2: 200, 3: 180, 4: 105, 5: 130, 6: 109, 7: 100, 8: 91, 9: 100}
    new = {3: 20, 4: 95, 5: 70, 6: 91, 7: 100, 8: 109, 9: 100}
    assert convergence_ns([old, new], FAIR, 300 * MS, 1000 * MS) == 300 * MS


def test_two_fair_bins_are_not_enough():
    flow = {3: 100, 4: 100, 5: 0, 6: 100, 7: 100}
    assert convergence_ns([flow], FAIR, 300 * MS, 800 * MS) is None


def test_a_flow_that_sends_nothing_never_converges():
    assert convergence_ns([dict.fromkeys(range(10), 100), {}], FAIR, 0, 1000 * MS) is None


def test_wire_bytes_of_a_message():
    assert wire_bytes(32 << 20) == 32768 * 1082 + 16 + 4  # spec Phase 4 step 6
    assert wire_bytes(4) == 42 + 12 + 16 + 4 + 4 + 4


def test_incast_roofline_is_the_target_downlink():
    scn = Scenario(
        id="x", collective="incast", cc_profile="paper", bytes=4 << 20, senders=(2, 3), target=0
    )
    # 2 x (4096 x 1082 + 20) bytes x 8 / 10^8 bit/s
    assert roofline_s(scn, 100_000_000) == pytest.approx(0.70910, abs=1e-5)


def converge_results(payload_per_bin):
    """Two flows into rank 0 with this much payload in every 100 ms bin from 0 to 0.8 s."""
    ids = [{"src": s, "dst": 0, "q": 0} for s in (2, 3)]
    bins = {str(i): payload_per_bin for i in range(8)}  # JSON turns keys into strings
    return {
        0: {"responders": [i | {"rx_bins": bins} for i in ids]},
        2: {"requesters": [ids[0]]},
        3: {"requesters": [ids[1]]},
    }


def test_fair_share_is_counted_in_frame_bytes_like_the_link_rate():
    scn = Scenario(
        id="x",
        collective="converge",
        cc_profile="paper",
        senders=(2,),
        joiners=(3,),
        join_ms=300,
        duration_ms=800,
    )
    # Fair is 50 Mbit/s = 625,000 frame bytes = 591,497 payload bytes per bin. The window's lower
    # edge is 532,347 payload bytes, so 533,000 only passes if headers are counted.
    assert convergence_s(converge_results(591_497), scn, 100_000_000) == 0
    assert convergence_s(converge_results(533_000), scn, 100_000_000) == 0
    assert convergence_s(converge_results(531_000), scn, 100_000_000) is None


def test_ce_to_rate_cut_pairs_the_nth_cnp_sent_with_the_nth_received():
    qp = {"src": 2, "dst": 0, "q": 0}
    results = {
        0: {"responders": [qp | {"cnp_times": [100, 200, 300]}]},
        2: {"requesters": [qp | {"cnp_log": [[110, 2.0, 1.0], [230, 1.0, 0.5], [320, 0.5, 0.2]]}]},
    }
    assert ce_to_rate_cut_ns(results) == 20
    assert ce_to_rate_cut_ns({}) is None


RATE = 100_000_000


def test_ring_roofline_when_acks_share_the_data_nic_is_the_spec_figure():
    assert ring_s(4 << 20, 8, 1, RATE, acks_share_nic=True) == pytest.approx(0.6216, abs=0.0005)
    assert ring_s(16 << 20, 8, 1, RATE, acks_share_nic=True) == pytest.approx(2.4863, abs=0.0005)


def test_the_rings_of_this_fabric_never_share_so_their_roofline_is_lower():
    # 14 steps x (512 x 1082 + 20) bytes x 8 / 10^8 bit/s
    scn = Scenario(id="x", collective="ring_allreduce", cc_profile="paper", bytes=4 << 20)
    assert roofline_s(scn, RATE) == pytest.approx(0.6204845, abs=1e-6)


def test_all_to_all_roofline_is_six_chunks_through_the_nic():
    # 6 x (512 x 1082 + 20) x 8 / 10^8, stretched by the 0.179% that ACKs take
    scn = Scenario(id="x", collective="alltoall", cc_profile="paper", bytes=4 << 20)
    assert roofline_s(scn, RATE) == pytest.approx(0.265922 / (1 - 0.0017875), rel=1e-4)


def test_the_all_to_all_roofline_is_the_nic_whatever_the_uplinks_are():
    # So whatever half-rate uplinks cost shows up in the ratio, not in the bound.
    a = Scenario(id="x", collective="alltoall", cc_profile="paper", bytes=4 << 20)
    b = Scenario(id="x", collective="alltoall", cc_profile="paper", bytes=4 << 20, oversub=2)
    assert roofline_s(a, RATE) == roofline_s(b, RATE)


def test_jain_fairness_and_max_over_mean():
    assert jfi([1, 1, 1, 1]) == 1.0
    assert jfi([1, 0, 0, 0]) == 0.25
    assert mmr([2, 1, 1, 0]) == 2.0
    assert mmr([5, 5, 5, 5]) == 1.0
    assert jfi([0, 0]) is None and mmr([0, 0]) is None


def test_bus_bandwidth_factors_of_nccl_tests():
    assert busbw_factor("ring_allreduce", 8) == 1.75
    assert busbw_factor("alltoall", 8) == 0.875


def test_iteration_time_runs_from_last_receive_to_last_receive():
    transfers = [
        {"id": 0, "iteration": 0},
        {"id": 1, "iteration": 0},
        {"id": 2, "iteration": 1},
        {"id": 3, "iteration": 1},
    ]
    results = {0: {"received": [[0, 110], [3, 340]]}, 1: {"received": [[1, 130], [2, 300]]}}
    assert iteration_times_ns(transfers, results, t_start_ns=100) == [30, 210]


def test_an_iteration_nobody_finished_has_no_time():
    transfers = [{"id": 0, "iteration": 0}, {"id": 1, "iteration": 1}]
    with pytest.raises(ValueError, match="iteration 1"):
        iteration_times_ns(transfers, {0: {"received": [[0, 110]]}}, t_start_ns=100)


def test_a_run_cut_off_by_the_time_limit_gives_a_lower_bound():
    transfers = [{"id": i, "iteration": i // 2} for i in range(8)]
    results = {0: {"received": [[2, 57], [3, 57], [1, 58], [0, 58], [6, 121]]}}
    # 2 of 4 iterations done after 163.5 s, so the first 3 took more than 54.5 s each on average.
    assert unfinished(transfers, results, 163.5, best=0.7, compute=0.1) == {
        "iterations_done": 2,
        "jct_ratio_above": pytest.approx(68.125),
        "comm_ratio_above": pytest.approx(77.714, abs=1e-3),
    }
    nothing = unfinished(transfers, {0: {"received": []}}, 250.0, best=1.2, compute=0.05)
    assert nothing["iterations_done"] == 0
    assert nothing["jct_ratio_above"] == pytest.approx(200.0)


def test_percentiles_of_a_list():
    values = [15, 20, 35, 40, 50]
    assert [percentile(values, p) for p in (0, 50, 95, 100)] == [15, 35, pytest.approx(48), 50]
    assert percentile([7], 99) == 7


def test_percentiles_of_a_histogram_are_upper_bin_edges():
    bins = {"0": 50, "3": 49, "100": 1}  # 10 us bins
    assert histogram_percentile(bins, 50, 10) == 10
    assert histogram_percentile(bins, 99, 10) == 40
    assert histogram_percentile(bins, 100, 10) == 1010
    assert histogram_percentile({}, 50, 10) is None


def test_summary_of_one_run():
    s = summary([1.0, 2.0, 3.0, 4.0])
    assert (s["mean"], s["p50"]) == (2.5, 2.5)
    assert (s["p95"], s["p99"]) == (pytest.approx(3.85), pytest.approx(3.97))


def test_spread_across_seeds():
    s = spread([1.0, 1.1, 0.9, 1.05, 0.95])
    assert s["mean"] == pytest.approx(1.0)
    assert s["stdev"] == pytest.approx(0.0790569)  # sample standard deviation
    assert s["cv"] == pytest.approx(0.0790569)
    assert (s["min"], s["max"], s["n"]) == (0.9, 1.1, 5)
    low, high = s["ci95"]
    assert 0.9 < low < 0.96 and 1.04 < high < 1.1
    assert s == spread([1.0, 1.1, 0.9, 1.05, 0.95])  # fixed bootstrap seed


def test_spread_of_a_single_seed_has_no_deviation():
    s = spread([1.5])
    assert (s["mean"], s["stdev"], s["cv"], s["ci95"]) == (1.5, None, None, None)
