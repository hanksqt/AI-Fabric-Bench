"""Collectives as transfer lists (spec Sections 2.1, 2.2 and Phase 6 step 1)."""

from collections import Counter

import pytest

from afb.collectives.schedule import CONTROL_QP, Scenario, ring_order, schedule
from afb.lab.gen import load_fabric

MIB = 1 << 20


def incast(**kw):
    base = {"id": "x", "collective": "incast", "cc_profile": "paper", "bytes": 2 * MIB}
    return Scenario(**{**base, "senders": (2, 3), "target": 0, "iterations": 3, **kw})


def test_incast_iterations_are_chained_by_a_token_from_the_target():
    ts = schedule(incast(compute_ms=100), range(8))
    by_id = {t.id: t for t in ts}
    data = [t for t in ts if t.q != CONTROL_QP]
    tokens = [t for t in ts if t.q == CONTROL_QP]
    assert [(t.iteration, t.src, t.dst, t.bytes) for t in data] == [
        (i, s, 0, 2 * MIB) for i in range(3) for s in (2, 3)
    ]
    # after iterations 0 and 1, one token per sender, 100 ms after all data has arrived
    assert [(t.iteration, t.src, t.dst, t.bytes, t.compute_ns) for t in tokens] == [
        (i, 0, s, 0, 100_000_000) for i in (1, 2) for s in (2, 3)
    ]
    for t in tokens:
        assert {(by_id[d].iteration, by_id[d].src) for d in t.deps} == {
            (t.iteration - 1, 2),
            (t.iteration - 1, 3),
        }
    for t in data:
        assert [(by_id[d].q, by_id[d].dst, by_id[d].iteration) for d in t.deps] == (
            [(CONTROL_QP, t.src, t.iteration)] if t.iteration else []
        )


def test_converge_is_one_endless_message_per_sender_and_late_senders_wait():
    scn = Scenario(
        id="x",
        collective="converge",
        cc_profile="paper",
        senders=(2, 3),
        joiners=(4, 5),
        target=0,
        duration_ms=8000,
        join_ms=3000,
    )
    ts = schedule(scn, range(8), rate_bps=100_000_000)
    assert [(t.src, t.dst, t.deps, t.compute_ns) for t in ts] == [
        (2, 0, (), 0),
        (3, 0, (), 0),
        (4, 0, (), 3_000_000_000),
        (5, 0, (), 3_000_000_000),
    ]
    assert all(t.bytes > 8 * 100_000_000 / 8 for t in ts)  # more than fits in 8 s


def test_ids_count_up_and_dependencies_point_back():
    ts = schedule(incast(), range(8))
    assert [t.id for t in ts] == list(range(len(ts)))
    assert all(d < t.id for t in ts for d in t.deps)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"collective": "gather"}, "collective"),
        ({"cc_profile": "bbr"}, "cc_profile"),
        ({"senders": (0, 2)}, "target"),
        ({"senders": ()}, "senders"),
        ({"bytes": 0}, "bytes"),
        ({"iterations": 0}, "iterations"),
    ],
)
def test_a_wrong_scenario_is_refused_with_the_field_named(change, problem):
    with pytest.raises(ValueError, match=problem):
        incast(**change)


def ring(**kw):
    base = {"id": "x", "collective": "ring_allreduce", "cc_profile": "paper", "bytes": 4 * MIB}
    return Scenario(**{**base, **kw})


def paths(transfers):
    """Distinct flows by the path the fabric gives them."""
    fabric = load_fabric()
    return Counter(fabric.path(*flow) for flow in {(t.src, t.dst) for t in transfers})


def test_rail_order_is_the_one_in_the_spec():
    assert ring_order("rail", range(8)) == [0, 1, 3, 2, 4, 5, 7, 6]
    assert ring_order("flat", range(8)) == list(range(8))


def test_rail_aligned_ring_never_crosses_a_spine():
    assert paths(schedule(ring(order="rail"), range(8))) == {"nvlink": 4, "leaf": 4}


def test_plain_ring_sends_four_flows_through_the_spines_all_from_leaf1_to_leaf0():
    ts = schedule(ring(order="flat"), range(8))
    assert paths(ts) == {"nvlink": 4, "spine": 4}
    fabric = load_fabric()
    cross = {(t.src, t.dst) for t in ts if fabric.path(t.src, t.dst) == "spine"}
    assert {(fabric.gpus[a].leaf, fabric.gpus[b].leaf) for a, b in cross} == {("leaf1", "leaf0")}
    assert cross == {(1, 2), (3, 4), (5, 6), (7, 0)}


def test_all_to_all_path_classes():
    scn = Scenario(id="x", collective="alltoall", cc_profile="paper", bytes=4 * MIB)
    ts = schedule(scn, range(8))
    assert paths(ts) == {"nvlink": 8, "leaf": 24, "spine": 24}
    assert {t.bytes for t in ts} == {MIB // 2}


def test_ring_has_14_steps_that_wait_for_the_previous_receive():
    ts = schedule(ring(order="flat", iterations=2, warmup=1, compute_ms=5), range(8))
    by_id = {t.id: t for t in ts}
    assert len(ts) == 3 * 14 * 8
    assert {t.bytes for t in ts} == {MIB // 2}
    for t in ts:
        assert t.dst == (t.src + 1) % 8
        deps = [by_id[d] for d in t.deps]
        if t.step:
            assert [(d.dst, d.iteration, d.step) for d in deps] == [
                (t.src, t.iteration, t.step - 1)
            ]
        elif t.iteration:
            assert [(d.dst, d.iteration, d.step) for d in deps] == [(t.src, t.iteration - 1, 13)]
        else:
            assert deps == []
        assert t.compute_ns == (5_000_000 if t.step == 0 else 0)


def test_ring_chunks_are_split_evenly_over_the_qps():
    ts = schedule(ring(order="flat", qps_per_flow=16), range(8))
    assert len(ts) == 14 * 8 * 16
    assert {t.bytes for t in ts} == {MIB // 32}
    step1 = [t for t in ts if t.step == 1 and t.src == 0]
    assert [t.q for t in step1] == list(range(16))
    assert all(len(t.deps) == 16 for t in step1)  # waits for all 16 parts of step 0


def test_the_next_all_to_all_waits_for_all_seven_receives():
    scn = Scenario(id="x", collective="alltoall", cc_profile="paper", bytes=4 * MIB, iterations=2)
    ts = schedule(scn, range(8))
    by_id = {t.id: t for t in ts}
    for t in ts:
        want = {(p, t.src) for p in range(8) if p != t.src} if t.iteration else set()
        assert {(by_id[d].src, by_id[d].dst) for d in t.deps} == want
