"""Source port selection on a made-up hash, so every outcome is known in advance."""

from collections import Counter

import pytest

from afb.lab.gen import load_fabric
from afb.lab.probe import candidates, choose_sports

FABRIC = load_fabric()
RING = [(1, 2, 0), (3, 4, 0), (5, 6, 0), (7, 0, 0)]  # the plain ring's flows over the spines
LOCAL = [(0, 1, 0), (2, 3, 0)]
ALL_TO_ALL = [
    (a, b, 0) for a in range(8) for b in range(8) if a != b and FABRIC.path(a, b) == "spine"
]


def fake_probe(ports, spine_of=lambda port: port % 4 + 1):
    return {
        (src, dst, port): f"spine{spine_of(port)}"
        for (src, dst, _), drawn in ports.items()
        for port in drawn
        if FABRIC.path(src, dst) == "spine"
    }


def spines(mode, qps, seed=1):
    ports = candidates(mode, qps, seed)
    probe_map = fake_probe(ports)
    chosen = choose_sports(mode, ports, probe_map, FABRIC)
    assert all(chosen[qp] in ports[qp] for qp in qps)
    return {qp: probe_map.get((qp[0], qp[1], port)) for qp, port in chosen.items()}


def test_ports_are_seeded_in_range_and_never_twice_on_one_gpu():
    qps = [(s, d, q) for s in range(8) for d in range(8) if d != s for q in range(16)]
    ports = candidates("random", qps, 7)
    assert ports == candidates("random", qps, 7) != candidates("random", qps, 8)
    many = candidates("aware", ALL_TO_ALL, 7)
    for drawn in (ports, many):
        for src in range(8):
            mine = [p for qp, ps in drawn.items() if qp[0] == src for p in ps]
            assert len(set(mine)) == len(mine)
            assert all(49152 <= p <= 65535 for p in mine)
    assert {len(p) for p in ports.values()} == {1}
    assert {len(p) for p in many.values()} == {32}


@pytest.mark.parametrize("seed", range(20))
def test_aware_gives_every_uplink_the_same_number_of_flows(seed):
    assert Counter(spines("aware", RING, seed).values()) == dict.fromkeys(
        ("spine1", "spine2", "spine3", "spine4"), 1
    )
    per_uplink = Counter(
        (FABRIC.gpus[qp[0]].leaf, spine) for qp, spine in spines("aware", ALL_TO_ALL, seed).items()
    )
    assert len(per_uplink) == 8 and set(per_uplink.values()) == {3}


@pytest.mark.parametrize("seed", range(20))
def test_worst_puts_every_flow_on_the_lowest_common_spine(seed):
    assert set(spines("worst", RING, seed).values()) == {"spine1"}


def test_worst_skips_a_spine_that_one_flow_cannot_reach():
    ports = candidates("worst", RING, 1)
    probe_map = fake_probe(ports)
    probe_map = {k: v for k, v in probe_map.items() if not (k[0] == 5 and v == "spine1")}
    chosen = choose_sports("worst", ports, probe_map, FABRIC)
    assert {probe_map[a, b, chosen[a, b, q]] for a, b, q in RING} == {"spine2"}


def test_flows_that_cross_no_spine_get_a_port_too():
    found = spines("aware", LOCAL + RING)
    assert [found[qp] for qp in LOCAL] == [None, None]
    assert len(found) == 6


def test_aware_refuses_when_balance_is_impossible():
    ports = candidates("aware", RING, 1)
    with pytest.raises(RuntimeError, match="spines that are full"):
        choose_sports("aware", ports, fake_probe(ports, lambda port: 1), FABRIC)


def test_an_unknown_mode_is_refused():
    ports = candidates("guess", RING, 1)
    with pytest.raises(ValueError, match="guess"):
        choose_sports("guess", ports, fake_probe(ports), FABRIC)
