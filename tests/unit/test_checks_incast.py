"""ECN accounting of Phase 8, on counters of real runs."""

import pytest

from afb.checks.p8 import marks_add_up


def kpi(ce, marks, drops, lost=None):
    lost = sum(drops.values()) if lost is None else lost
    return {"ce_seen": ce, "ecn_marks": marks, "drops": drops, "lost_data": lost}


@pytest.mark.parametrize(
    "run",
    [
        kpi(2641, {"leaf0 eth5": 2641}, {}),
        kpi(2641, {"leaf0 eth5": 2641, "leaf1 eth1": 8}, {}),  # all 8 were marked again at eth5
        kpi(80530, {"leaf0 eth5": 80529, "leaf1 eth1": 2}, {}),  # one of the 2 was not
        kpi(
            90140,
            {"leaf0 eth5": 104764, "leaf1 eth1": 823, "leaf1 eth2": 748},
            {"leaf0 eth5": 14624, "leaf1 eth1": 199, "leaf1 eth2": 197},
        ),
        kpi(187813, {"leaf0 eth5": 187813}, {"leaf0 eth5": 68}, lost=0),  # 68 ARP replies
        kpi(187962, {"leaf0 eth5": 187969}, {"leaf0 eth5": 8}, lost=7),
        kpi(0, {}, {"leaf0 eth5": 5000}),  # no congestion control, so no marks at all
    ],
)
def test_marks_that_left_the_last_queue_are_the_ones_seen(run):
    assert marks_add_up(run)


def test_a_run_cut_off_with_full_queues_has_no_marks_to_compare():
    # 1852 packets were still on their way through two full queues when the time ran out.
    cut = kpi(0, {}, {"leaf0 eth5": 4795927}, lost=4797779) | {"iterations_done": 2}
    assert marks_add_up(cut)
    assert not marks_add_up(cut | {"ce_seen": 1})
    assert not marks_add_up(cut | {"ecn_marks": {"leaf0 eth5": 1}})


@pytest.mark.parametrize(
    "run",
    [
        kpi(2640, {"leaf0 eth5": 2641}, {}),
        kpi(2642, {"leaf0 eth5": 2641}, {}),
        kpi(104764, {"leaf0 eth5": 104764}, {"leaf0 eth5": 14624}),
        kpi(187961, {"leaf0 eth5": 187969}, {"leaf0 eth5": 8}, lost=7),
        kpi(187963, {"leaf0 eth5": 187969}, {"leaf0 eth5": 8}, lost=7),
        kpi(2641, {"leaf0 eth5": 2641}, {}, lost=1),  # lost, and no switch dropped it
        kpi(0, {}, {}, lost=1),  # the same without congestion control
        kpi(3, {}, {"leaf0 eth5": 5000}),
    ],
)
def test_a_single_unexplained_mark_is_noticed(run):
    assert not marks_add_up(run)
