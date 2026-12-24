"""Collectives as transfer lists (spec Sections 2.1, 2.2 and Phase 6 step 1)."""

import pytest

from afb.collectives.schedule import CONTROL_QP, Scenario, schedule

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
