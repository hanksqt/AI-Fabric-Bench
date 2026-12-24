"""KPI arithmetic against numbers worked out by hand."""

import pytest

from afb.collectives.schedule import Scenario
from afb.kpi.metrics import ce_to_rate_cut_ns, convergence_ns, convergence_s
from afb.kpi.roofline import roofline_s, wire_bytes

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
